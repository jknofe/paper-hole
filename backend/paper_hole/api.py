"""HTTP routes. Files are addressed by document id, never by a requested path."""

import mimetypes
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.background import BackgroundTask

from .bundle import MAX_BUNDLE_ITEMS, build_bundle
from .index import Scanner, connect
from .search import active_documents, search
from .tags import add_manual_tag, list_tags, remove_tag


class TagInput(BaseModel):
    tag: str


class BundleInput(BaseModel):
    ids: list[int]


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
) -> FastAPI:
    scanner = Scanner(root, data, interval=scan_interval)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        scanner.start()
        scanner.start_periodic()
        try:
            yield
        finally:
            scanner.stop()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.scanner = scanner

    def pdf_of(doc_id: int) -> Path:
        with connect(scanner.database) as db:
            row = db.execute("SELECT path FROM documents WHERE id = ?", (doc_id,)).fetchone()
        if row:
            pdf = (root / row["path"]).resolve()
            if pdf.is_relative_to(root.resolve()) and pdf.is_file():
                return pdf
        raise HTTPException(404)

    @app.get("/api/documents")
    def documents(q: str = "") -> dict:
        with connect(scanner.database) as db:
            return search(db, q[:MAX_QUERY])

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
    )
