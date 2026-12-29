"""Saves imported PDFs as <import folder>/<year>/<month>/<name>.pdf."""

import os
import re
from collections.abc import AsyncIterator
from itertools import count
from pathlib import Path
from typing import BinaryIO

# PDF readers accept the header anywhere in the first 1024 bytes.
HEADER, HEADER_RANGE = b"%PDF-", 1024
MAX_STEM_BYTES = 200


class NotAPdf(Exception):
    pass


def safe_stem(name: str) -> str:
    """The file name without folders, ending, hidden-file dots and control characters."""
    name = re.sub(r"[\x00-\x1f\x7f]", "", re.split(r"[/\\]", name)[-1])
    name = re.sub(r"\.pdf$", "", name.strip(), flags=re.IGNORECASE).lstrip(". ")
    return name.encode()[:MAX_STEM_BYTES].decode(errors="ignore").strip() or "document"


def _create(folder: Path, stem: str) -> BinaryIO:
    """A new file; a name that is taken gets a number, nothing is overwritten."""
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

    folder = root / f"{year:04}" / f"{month:02}"
    folder.mkdir(parents=True, exist_ok=True)
    file = _create(folder, safe_stem(name))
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
