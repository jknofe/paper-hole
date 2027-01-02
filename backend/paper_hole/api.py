"""HTTP routes. Files are addressed by document id, never by a requested path."""

import mimetypes
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.background import BackgroundTask

from .bundle import MAX_BUNDLE_ITEMS, build_bundle
from .email_sync import DEFAULT_LOOKBACK_YEARS, DEFAULT_SYNC_INTERVAL, EmailSyncService
from .imap_client import ImapError
from .index import Scanner, connect
from .search import active_documents, search
from .tags import add_manual_tag, list_tags, remove_tag
from .upload import UploadTooLargeError, receive_uploads
from .vault import (
    CredentialVault,
    InvalidMasterPasswordError,
    VaultAlreadyInitializedError,
    VaultLockedError,
    VaultNotInitializedError,
)


class TagInput(BaseModel):
    tag: str


class BundleInput(BaseModel):
    ids: list[int]


class VaultSetupInput(BaseModel):
    master_password: str
    auto_lock_hours: int | None = None


class VaultUnlockInput(BaseModel):
    master_password: str


class VaultRotateInput(BaseModel):
    current_password: str
    new_password: str


class VaultConfigInput(BaseModel):
    auto_lock_hours: int | None = None


class VaultResetInput(BaseModel):
    confirm: bool = False


class EmailAccountCreateInput(BaseModel):
    name: str = ""
    provider: str
    host: str = ""
    port: int | None = None
    username: str
    password: str
    folders: list[str] | None = None
    lookback_years: int = DEFAULT_LOOKBACK_YEARS
    enabled: bool = True
    trigger_backfill: bool = True


class EmailAccountUpdateInput(BaseModel):
    name: str | None = None
    provider: str | None = None
    host: str | None = None
    port: int | None = None
    username: str | None = None
    password: str | None = None
    folders: list[str] | None = None
    lookback_years: int | None = None
    enabled: bool | None = None


class EmailAccountTestInput(BaseModel):
    provider: str
    host: str = ""
    port: int | None = None
    username: str
    password: str
    folders: list[str] | None = None


class EmailAccountTestSavedInput(BaseModel):
    provider: str | None = None
    host: str | None = None
    port: int | None = None
    username: str | None = None
    folders: list[str] | None = None


class EmailSyncInput(BaseModel):
    account_id: int | None = None


class EmailSettingsInput(BaseModel):
    exclusion_patterns: list[str]


# The file may change on a rescan; its URL then carries a new version.
CACHED = {"Cache-Control": "private, max-age=31536000, immutable"}
MAX_QUERY = 200

mimetypes.add_type("application/manifest+json", ".webmanifest")
mimetypes.add_type("text/javascript", ".mjs")


def create_app(
    root: Path,
    data: Path,
    static: Path | None = None,
    scan_interval: float = 0,
    email_sync_interval: float = 0,
) -> FastAPI:
    scanner = Scanner(root, data, interval=scan_interval)
    email_root = (data / "email_pdfs").resolve()
    upload_root = (data / "uploaded_pdfs").resolve()
    upload_root.mkdir(parents=True, exist_ok=True)
    vault = CredentialVault(scanner.database)
    email_sync = EmailSyncService(
        scanner.database,
        email_root,
        scanner.thumbs,
        scanner,
        vault,
        sync_interval=email_sync_interval,
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        scanner.start()
        scanner.start_periodic()
        email_sync.start_periodic()
        try:
            yield
        finally:
            email_sync.stop()
            vault.lock()
            scanner.stop()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.scanner = scanner
    app.state.vault = vault
    app.state.email_sync = email_sync

    @app.middleware("http")
    async def no_store_email_api(request: Request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/api/email/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    def pdf_of(doc_id: int) -> Path:
        roots = {
            "folder": root.resolve(),
            "email": email_root,
            "upload": upload_root,
        }
        with connect(scanner.database) as db:
            row = db.execute(
                "SELECT path, source FROM documents WHERE id = ?", (doc_id,)
            ).fetchone()
        if row:
            base = roots.get(row["source"])
            if base is not None:
                pdf = (base / row["path"]).resolve()
                if pdf.is_relative_to(base) and pdf.is_file():
                    return pdf
        raise HTTPException(404)

    @app.get("/api/documents")
    def documents(q: str = "") -> dict:
        with connect(scanner.database) as db:
            return search(db, q[:MAX_QUERY])

    @app.post("/api/documents/upload")
    async def upload_documents(
        request: Request,
        filename: str = "",
        modified: int | None = None,
    ) -> dict:
        try:
            return await receive_uploads(
                request,
                filename=filename,
                modified=modified,
                database=scanner.database,
                upload_root=upload_root,
                thumbs_dir=scanner.thumbs,
                scanner=scanner,
            )
        except UploadTooLargeError:
            raise HTTPException(413, detail="file too large") from None
        except ValueError as exc:
            raise HTTPException(400, detail=str(exc)) from None

    @app.get("/api/documents/{doc_id}/file")
    def document(doc_id: int, download: bool = False) -> FileResponse:
        pdf = pdf_of(doc_id)
        return FileResponse(
            pdf,
            media_type="application/pdf",
            filename=pdf.name,
            content_disposition_type="attachment" if download else "inline",
            headers={"Cache-Control": "no-cache"} if download else CACHED,
        )

    @app.get("/api/documents/{doc_id}/thumb")
    def thumb(doc_id: int) -> FileResponse:
        image = scanner.thumbnail(doc_id)
        if not image.is_file():
            raise HTTPException(404)
        return FileResponse(image, media_type="image/jpeg", headers=CACHED)

    @app.get("/api/tags")
    def tags() -> dict:
        with connect(scanner.database) as db:
            return {"tags": list_tags(db, set(active_documents(db)))}

    def ensure_doc(doc_id: int) -> None:
        with connect(scanner.database) as db:
            row = db.execute("SELECT 1 FROM documents WHERE id = ?", (doc_id,)).fetchone()
        if not row:
            raise HTTPException(404)

    @app.post("/api/documents/{doc_id}/tags")
    def add_doc_tag(doc_id: int, body: TagInput) -> dict:
        ensure_doc(doc_id)
        try:
            with connect(scanner.database) as db:
                updated = add_manual_tag(db, doc_id, body.tag)
        except ValueError:
            raise HTTPException(400, detail="invalid tag") from None
        scanner.bump_revision()
        return {"tags": updated}

    @app.delete("/api/documents/{doc_id}/tags/{slug}")
    def delete_doc_tag(doc_id: int, slug: str) -> dict:
        ensure_doc(doc_id)
        with connect(scanner.database) as db:
            updated = remove_tag(db, doc_id, slug)
        scanner.bump_revision()
        return {"tags": updated}

    @app.post("/api/bundle")
    def bundle_documents(body: BundleInput) -> FileResponse:
        ids = list(dict.fromkeys(body.ids))
        if not ids or len(ids) > MAX_BUNDLE_ITEMS or any(doc_id <= 0 for doc_id in ids):
            raise HTTPException(400, detail="invalid bundle")
        files = [pdf_of(doc_id) for doc_id in ids]
        archive = build_bundle(files)
        return FileResponse(
            archive,
            media_type="application/zip",
            filename="paper-hole-bundle.zip",
            headers={"Cache-Control": "no-cache"},
            background=BackgroundTask(archive.unlink, missing_ok=True),
        )

    @app.get("/api/scan")
    def scan_status() -> dict:
        return scanner.status()

    @app.post("/api/scan", status_code=202)
    def rescan() -> dict:
        scanner.start()
        return scanner.status()

    @app.get("/api/email/vault")
    def email_vault_status() -> dict:
        return vault.status()

    @app.post("/api/email/vault/setup", status_code=201)
    def email_vault_setup(body: VaultSetupInput) -> dict:
        try:
            return vault.initialize(body.master_password, auto_lock_hours=body.auto_lock_hours)
        except VaultAlreadyInitializedError:
            raise HTTPException(409, detail="vault already initialized") from None
        except ValueError as exc:
            raise HTTPException(400, detail=str(exc)) from None

    @app.post("/api/email/vault/unlock")
    def email_vault_unlock(body: VaultUnlockInput) -> dict:
        try:
            return vault.unlock(body.master_password)
        except VaultNotInitializedError:
            raise HTTPException(409, detail="vault not initialized") from None
        except InvalidMasterPasswordError:
            raise HTTPException(401, detail="invalid master password") from None

    @app.post("/api/email/vault/lock")
    def email_vault_lock() -> dict:
        return vault.lock()

    @app.post("/api/email/vault/reset")
    def email_vault_reset(body: VaultResetInput) -> dict:
        if not body.confirm:
            raise HTTPException(400, detail="confirmation required")
        status = vault.reset()
        email_sync.notify_vault_reset()
        return status

    @app.post("/api/email/vault/rotate")
    def email_vault_rotate(body: VaultRotateInput) -> dict:
        try:
            return vault.rotate_master_password(body.current_password, body.new_password)
        except VaultNotInitializedError:
            raise HTTPException(409, detail="vault not initialized") from None
        except InvalidMasterPasswordError:
            raise HTTPException(401, detail="invalid master password") from None
        except ValueError as exc:
            raise HTTPException(400, detail=str(exc)) from None

    @app.put("/api/email/vault/config")
    def email_vault_config(body: VaultConfigInput) -> dict:
        try:
            return vault.set_auto_lock(body.auto_lock_hours)
        except VaultLockedError:
            raise HTTPException(423, detail="vault_locked") from None
        except VaultNotInitializedError:
            raise HTTPException(409, detail="vault not initialized") from None
        except ValueError as exc:
            raise HTTPException(400, detail=str(exc)) from None

    @app.get("/api/email/accounts")
    def email_accounts_list() -> dict:
        return {"accounts": email_sync.list_accounts()}

    @app.post("/api/email/accounts", status_code=201)
    def email_accounts_create(body: EmailAccountCreateInput) -> dict:
        try:
            return email_sync.add_account(
                name=body.name,
                provider=body.provider,
                host=body.host,
                port=body.port,
                username=body.username,
                password=body.password,
                folders=body.folders,
                lookback_years=body.lookback_years,
                enabled=body.enabled,
                trigger_backfill=body.trigger_backfill,
            )
        except VaultLockedError:
            raise HTTPException(423, detail="vault_locked") from None
        except ValueError as exc:
            raise HTTPException(400, detail=str(exc)) from None

    @app.put("/api/email/accounts/{account_id}")
    def email_accounts_update(account_id: int, body: EmailAccountUpdateInput) -> dict:
        try:
            updated = email_sync.update_account(
                account_id,
                name=body.name,
                provider=body.provider,
                host=body.host,
                port=body.port,
                username=body.username,
                password=body.password,
                folders=body.folders,
                lookback_years=body.lookback_years,
                enabled=body.enabled,
            )
        except VaultLockedError:
            raise HTTPException(423, detail="vault_locked") from None
        except ValueError as exc:
            raise HTTPException(400, detail=str(exc)) from None
        if updated is None:
            raise HTTPException(404)
        return updated

    @app.delete("/api/email/accounts/{account_id}")
    def email_accounts_delete(account_id: int) -> dict:
        if not email_sync.delete_account(account_id):
            raise HTTPException(404)
        return {"deleted": True}

    @app.post("/api/email/accounts/test")
    def email_accounts_test_params(body: EmailAccountTestInput) -> dict:
        try:
            return email_sync.test_connection_params(
                provider=body.provider,
                host=body.host,
                port=body.port,
                username=body.username,
                password=body.password,
                folders=body.folders,
            )
        except (ValueError, ImapError) as exc:
            raise HTTPException(400, detail=str(exc)) from None

    @app.post("/api/email/accounts/{account_id}/test")
    def email_accounts_test_saved(
        account_id: int, body: EmailAccountTestSavedInput | None = None
    ) -> dict:
        try:
            result = email_sync.test_account(
                account_id,
                provider=body.provider if body else None,
                host=body.host if body else None,
                port=body.port if body else None,
                username=body.username if body else None,
                folders=body.folders if body else None,
            )
        except VaultLockedError:
            raise HTTPException(423, detail="vault_locked") from None
        except (ValueError, ImapError) as exc:
            raise HTTPException(400, detail=str(exc)) from None
        if result is None:
            raise HTTPException(404)
        return result

    @app.get("/api/email/sync")
    def email_sync_status() -> dict:
        return email_sync.status()

    @app.get("/api/email/logs")
    def email_logs(after: int = 0) -> dict:
        return email_sync.get_logs(after=max(0, after))

    @app.delete("/api/email/logs")
    def email_logs_clear() -> dict:
        return email_sync.clear_logs()

    @app.post("/api/email/sync", status_code=202)
    def email_sync_start(body: EmailSyncInput | None = None):
        account_id = body.account_id if body else None
        try:
            return email_sync.start_sync(account_id=account_id, trigger="manual")
        except VaultLockedError:
            return JSONResponse(
                status_code=423,
                content={"status": "vault_locked", "detail": "vault_locked"},
            )

    @app.get("/api/email/settings")
    def email_settings_get() -> dict:
        return email_sync.get_settings()

    @app.put("/api/email/settings")
    def email_settings_update(body: EmailSettingsInput) -> dict:
        return email_sync.update_settings(body.exclusion_patterns)

    if static:
        # Otherwise browsers keep the old page, and its old scripts, after an update.
        @app.get("/")
        def page() -> FileResponse:
            return FileResponse(static / "index.html", headers={"Cache-Control": "no-cache"})

        app.mount("/", StaticFiles(directory=static, html=True))
    return app


def app() -> FastAPI:
    """Entry point for uvicorn --factory, configured by the container."""
    return create_app(
        Path(os.environ.get("PDF_ROOT", "/pdfs")),
        Path(os.environ.get("DATA_DIR", "/data")),
        Path(os.environ.get("STATIC_DIR", "/app/static")),
        max(0.0, float(os.environ.get("SCAN_INTERVAL", "60"))),
        max(0.0, float(os.environ.get("EMAIL_SYNC_INTERVAL", str(int(DEFAULT_SYNC_INTERVAL))))),
    )
