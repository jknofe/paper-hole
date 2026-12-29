"""HTTP routes. Files are addressed by document id, never by a requested path."""

import mimetypes
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated
from urllib.parse import unquote

from fastapi import FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .importing import NotAPdf, save
from .index import Scanner, connect, file_hash
from .search import search

# The file may change on a rescan; its URL then carries a new version.
CACHED = {"Cache-Control": "private, max-age=31536000, immutable"}
MAX_QUERY = 200

mimetypes.add_type("application/manifest+json", ".webmanifest")
mimetypes.add_type("text/javascript", ".mjs")


def create_app(
    root: Path, data: Path, static: Path | None = None, imports: Path | None = None
) -> FastAPI:
    scanner = Scanner(root, data)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        scanner.start()
        yield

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

    @app.get("/api/scan")
    def scan_status() -> dict:
        return scanner.status()

    @app.post("/api/scan", status_code=202)
    def rescan() -> dict:
        scanner.start()
        return scanner.status()

    if imports:
        # Imports of this run by content; the index knows them only after a scan.
        imported: dict[str, Path] = {}

        def is_copy(pdf: Path) -> bool:
            """Whether another file in the library has the same bytes."""
            content = file_hash(pdf)
            if content is None:
                return False
            with connect(scanner.database) as db:
                rows = db.execute("SELECT path FROM documents WHERE hash = ?", (content,))
                others = {root / row["path"] for row in rows}
            others.add(imported.get(content, pdf))
            # Read again: the file may be gone or changed since the scan.
            if any(other != pdf and file_hash(other) == content for other in others):
                return True
            imported[content] = pdf
            return False

        @app.post("/api/import", status_code=201)
        async def import_pdf(
            request: Request,
            response: Response,
            year: Annotated[int, Query(ge=1900, le=9999)],
            month: Annotated[int, Query(ge=1, le=12)],
            modified: Annotated[int, Query(ge=0, description="milliseconds")],
            # A header, because the log shows URLs and file names are private.
            x_file_name: Annotated[str, Header()],
        ) -> None:
            # Also keeps other websites out: browsers let them send only plain types.
            if request.headers.get("content-type") != "application/pdf":
                raise HTTPException(415)
            try:
                name = unquote(x_file_name)
                pdf = await save(imports, name, year, month, modified / 1000, request.stream())
            except NotAPdf:
                raise HTTPException(415) from None
            if is_copy(pdf):
                # Only the upload from just now; the file that was there stays.
                pdf.unlink()
                response.status_code = 200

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
        Path(os.environ.get("LIBRARY_ROOT", "/library")),
        Path(os.environ.get("DATA_DIR", "/data")),
        Path(os.environ.get("STATIC_DIR", "/app/static")),
        Path(os.environ.get("IMPORT_ROOT", "/library/import")),
    )
