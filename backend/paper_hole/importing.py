"""The app's own folder: imported PDFs as <year>/<month>/<name>.pdf."""

import logging
import os
import re
import shutil
import threading
import time
from collections.abc import AsyncIterator
from itertools import count
from pathlib import Path
from typing import BinaryIO

from .index import Scanner, connect, file_hash, find_pdfs

log = logging.getLogger("uvicorn.error")

# PDF readers accept the header anywhere in the first 1024 bytes.
HEADER, HEADER_RANGE = b"%PDF-", 1024
MAX_STEM_BYTES = 200
# A file in the import folder that changes within this time is still being written.
SETTLE_SECONDS = 2


class NotAPdf(Exception):
    pass


def safe_stem(name: str) -> str:
    """The file name without folders, ending, hidden-file dots and control characters."""
    name = re.sub(r"[\x00-\x1f\x7f]", "", re.split(r"[/\\]", name)[-1])
    name = re.sub(r"\.pdf$", "", name.strip(), flags=re.IGNORECASE).lstrip(". ")
    return name.encode()[:MAX_STEM_BYTES].decode(errors="ignore").strip() or "document"


def _create(root: Path, year: int, month: int, stem: str) -> BinaryIO:
    """A new file; a name that is taken gets a number, nothing is overwritten."""
    folder = root / f"{year:04}" / f"{month:02}"
    folder.mkdir(parents=True, exist_ok=True)
    for number in count(1):
        name = f"{stem}.pdf" if number == 1 else f"{stem} ({number}).pdf"
        try:
            return (folder / name).open("xb")
        except FileExistsError:
            continue
    raise AssertionError("unreachable")


async def save(
    root: Path, name: str, year: int, month: int, modified: float, chunks: AsyncIterator[bytes]
) -> Path:
    """Store one upload and give it its original modification time (in seconds)."""
    head = b""
    async for chunk in chunks:
        head += chunk
        if len(head) >= HEADER_RANGE:
            break
    if HEADER not in head[:HEADER_RANGE]:
        raise NotAPdf

    file = _create(root, year, month, safe_stem(name))
    path = Path(file.name)
    try:
        with file:
            file.write(head)
            async for chunk in chunks:
                file.write(chunk)
        os.utime(path, (modified, modified))
    except BaseException:
        # Half an upload is worth nothing; the file is the one created above.
        path.unlink(missing_ok=True)
        raise
    return path


def _state(stat: os.stat_result) -> tuple[int, int, int]:
    return stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


class Library:
    """Takes in PDFs from the browser and from the import folder, each content once."""

    def __init__(self, scanner: Scanner, folder: Path, inbox: Path | None = None) -> None:
        self.scanner = scanner
        self.folder = folder
        self.inbox = inbox
        # Additions of this run by content; the index knows them only after a scan.
        self._added: dict[str, Path] = {}
        # Two copies must not both be dropped because of each other.
        self._lock = threading.Lock()

    def _has(self, content: str, pdf: Path) -> bool:
        """Whether another file than pdf holds this content, read from disk now."""
        with connect(self.scanner.database) as db:
            rows = db.execute("SELECT path FROM documents WHERE hash = ?", (content,))
            others = {self.scanner.root / row["path"] for row in rows}
        others.add(self._added.get(content, pdf))
        inode = pdf.stat().st_ino
        # The inode tells when nested folders show the same file under two paths.
        return any(file_hash(other) == content and other.stat().st_ino != inode for other in others)

    async def upload(
        self, name: str, year: int, month: int, modified: float, chunks: AsyncIterator[bytes]
    ) -> bool:
        """Save a PDF sent by the browser; False if its content was already there."""
        pdf = await save(self.folder, name, year, month, modified, chunks)
        content = file_hash(pdf)
        with self._lock:
            if content and self._has(content, pdf):
                # Only the upload from just now; the file that was there stays.
                pdf.unlink()
                return False
            if content:
                self._added[content] = pdf
        return True

    def collect(self) -> bool:
        """Move the PDFs of the import folder here; False if one had to stay."""
        if not self.inbox or not self.inbox.is_dir():
            return True
        found, errors = find_pdfs(self.inbox)
        if found:
            time.sleep(SETTLE_SECONDS)
        complete = not errors
        # Of several copies, the oldest with the shortest path gives the name.
        for path in sorted(found, key=lambda path: (found[path].st_mtime_ns, len(path), path)):
            try:
                taken = self._take(self.inbox / path, found[path])
            except OSError as error:
                # The file name is private and stays out of the log.
                log.error("one PDF could not be imported: %s", type(error).__name__)
                taken = False
            complete = complete and taken
        return complete

    def _take(self, pdf: Path, seen: os.stat_result) -> bool:
        """Copy one PDF, check the copy, and only then delete it from the import folder."""
        with pdf.open("rb") as file:
            if HEADER not in file.read(HEADER_RANGE):
                return False
        content = file_hash(pdf)
        with self._lock:
            if content is None or _state(pdf.stat()) != _state(seen):
                return False
            if not self._has(content, pdf):
                self._added[content] = self._copy(pdf, seen, content)
            if _state(pdf.stat()) != _state(seen):
                return False
            pdf.unlink()
        folder = pdf.parent
        while folder != self.inbox and not any(folder.iterdir()):
            folder.rmdir()
            folder = folder.parent
        return True

    def _copy(self, pdf: Path, seen: os.stat_result, content: str) -> Path:
        day = time.localtime(seen.st_mtime)
        with pdf.open("rb") as source:
            file = _create(self.folder, day.tm_year, day.tm_mon, safe_stem(pdf.name))
            copy = Path(file.name)
            try:
                with file:
                    shutil.copyfileobj(source, file)
                    file.flush()
                    os.fsync(file.fileno())
                os.utime(copy, ns=(seen.st_mtime_ns, seen.st_mtime_ns))
                if file_hash(copy) != content:
                    raise OSError("the copy differs")
            except BaseException:
                copy.unlink(missing_ok=True)
                raise
        return copy
