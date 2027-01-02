"""Browser PDF upload handling with streaming writes, magic check, and SHA-256 deduplication.

Zero extra third-party dependencies: supports raw streaming uploads (O(1) memory)
and multipart/form-data parsed with stdlib email.policy.HTTP.
"""

import email
import email.policy
import hashlib
import os
import tempfile
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import anyio
from fastapi import Request

from . import index
from .email_filter import PDF_MAGIC, sanitize_filename

MAX_UPLOAD_BYTES = 50 * 1024 * 1024
MIN_VALID_YEAR = 1980

_UPLOAD_LOCK = threading.Lock()


class UploadTooLargeError(Exception):
    """Raised when an upload payload exceeds MAX_UPLOAD_BYTES."""


def _clamp_mtime_seconds(modified_ms: int | float | None) -> float | None:
    if modified_ms is None:
        return None
    try:
        ts = float(modified_ms) / 1000.0
        dt = datetime.fromtimestamp(ts, tz=UTC)
    except (OSError, OverflowError, ValueError):
        return None
    if dt.year < MIN_VALID_YEAR or ts > time.time() + 86400:
        return None
    return ts


def ingest_pdf_file(
    temp_path: Path,
    raw_filename: str,
    *,
    database: Path,
    upload_root: Path,
    thumbs_dir: Path,
    scanner: index.Scanner,
    modified_ms: int | None = None,
) -> tuple[str, int | None]:
    """Validate, deduplicate, store, extract, and thumbnail one uploaded PDF.

    Always removes ``temp_path`` if it has not been moved into ``upload_root``.
    Returns ``(status, doc_id)`` where status is ``"imported"``, ``"duplicate"``,
    or ``"rejected"``.
    """
    try:
        if not raw_filename.strip().lower().endswith(".pdf"):
            return "rejected", None
        stat = temp_path.stat()
        if stat.st_size <= 0 or stat.st_size > MAX_UPLOAD_BYTES:
            return "rejected", None
        with temp_path.open("rb") as handle:
            if handle.read(len(PDF_MAGIC)) != PDF_MAGIC:
                return "rejected", None
            handle.seek(0)
            sha256 = hashlib.file_digest(handle, "sha256").hexdigest()

        with index.connect(database) as db:
            if db.execute("SELECT 1 FROM documents WHERE hash = ?", (sha256,)).fetchone():
                return "duplicate", None

        safe_name = sanitize_filename(raw_filename)
        rel_dir = Path(sha256[:16])
        target_dir = upload_root / rel_dir
        target = target_dir / safe_name
        rel_path = (rel_dir / safe_name).as_posix()

        # Extract text on the unique temp file outside the lock so slow PDFs do
        # not block other uploads, and never replace target until dedupe wins.
        ts = _clamp_mtime_seconds(modified_ms)
        if ts is not None:
            os.utime(temp_path, (ts, ts))
        target_stat = temp_path.stat()
        pages = index.extract_pages(temp_path)

        with _UPLOAD_LOCK, index.connect(database) as db:
            if db.execute("SELECT 1 FROM documents WHERE hash = ?", (sha256,)).fetchone():
                return "duplicate", None
            target_dir.mkdir(parents=True, exist_ok=True)
            os.replace(temp_path, target)
            try:
                doc_id = index.store(
                    db,
                    rel_path,
                    target_stat.st_size,
                    target_stat.st_mtime_ns,
                    pages,
                    content=sha256,
                    source="upload",
                )
            except BaseException:
                target.unlink(missing_ok=True)
                raise
        index.render_thumbnail(target, thumbs_dir / f"{doc_id}.jpg")
        scanner.bump_revision()
        return "imported", doc_id
    finally:
        temp_path.unlink(missing_ok=True)


def _write_temp(upload_root: Path, data: bytes) -> Path:
    upload_root.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=upload_root, prefix=".upload-", delete=False) as tmp:
        tmp.write(data)
        return Path(tmp.name)


async def receive_uploads(
    request: Request,
    *,
    filename: str = "",
    modified: int | None = None,
    database: Path,
    upload_root: Path,
    thumbs_dir: Path,
    scanner: index.Scanner,
) -> dict[str, Any]:
    """Receive one raw PDF stream or a multipart/form-data batch and ingest it."""
    upload_root.mkdir(parents=True, exist_ok=True)

    content_length = request.headers.get("content-length")
    if content_length:
        try:
            if int(content_length) > MAX_UPLOAD_BYTES:
                raise UploadTooLargeError("file too large")
        except ValueError:
            pass

    content_type = request.headers.get("content-type", "")
    pending: list[tuple[Path, str]] = []

    try:
        if content_type.lower().startswith("multipart/form-data"):
            buf = bytearray()
            async for chunk in request.stream():
                if not chunk:
                    continue
                if len(buf) + len(chunk) > MAX_UPLOAD_BYTES:
                    raise UploadTooLargeError("file too large")
                buf.extend(chunk)
            header = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode(
                "latin-1", errors="ignore"
            )
            msg = email.message_from_bytes(header + bytes(buf), policy=email.policy.HTTP)
            for part in msg.walk():
                if part.is_multipart():
                    continue
                part_name = part.get_filename()
                if part_name is None:
                    continue
                payload = part.get_payload(decode=True) or b""
                pending.append((_write_temp(upload_root, payload), part_name))
            if not pending:
                raise ValueError("no files uploaded")
        else:
            raw_name = filename.strip() or request.headers.get("x-filename", "").strip()
            if not raw_name:
                raise ValueError("filename required")
            with tempfile.NamedTemporaryFile(
                dir=upload_root, prefix=".upload-", delete=False
            ) as tmp:
                temp_path = Path(tmp.name)
                written = 0
                try:
                    async for chunk in request.stream():
                        if not chunk:
                            continue
                        written += len(chunk)
                        if written > MAX_UPLOAD_BYTES:
                            raise UploadTooLargeError("file too large")
                        tmp.write(chunk)
                except BaseException:
                    tmp.close()
                    temp_path.unlink(missing_ok=True)
                    raise
            pending.append((temp_path, raw_name))
    except BaseException:
        for temp_path, _ in pending:
            temp_path.unlink(missing_ok=True)
        raise

    def _ingest_all() -> dict[str, Any]:
        imported = 0
        duplicates = 0
        rejected = 0
        ids: list[int] = []
        for temp_path, raw_name in pending:
            status, doc_id = ingest_pdf_file(
                temp_path,
                raw_name,
                database=database,
                upload_root=upload_root,
                thumbs_dir=thumbs_dir,
                scanner=scanner,
                modified_ms=modified,
            )
            if status == "imported" and doc_id is not None:
                imported += 1
                ids.append(doc_id)
            elif status == "duplicate":
                duplicates += 1
            else:
                rejected += 1
        return {
            "imported": imported,
            "duplicates": duplicates,
            "rejected": rejected,
            "ids": ids,
        }

    try:
        return await anyio.to_thread.run_sync(_ingest_all)
    finally:
        for temp_path, _ in pending:
            temp_path.unlink(missing_ok=True)
