"""HTTP routes. Files are addressed by document id, never by a requested path."""

import mimetypes
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .index import Scanner, connect
from .search import search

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
