"""Build ZIP document bundles on disk with stdlib zipfile (memory-friendly for Pi 4)."""

import tempfile
import zipfile
from pathlib import Path, PurePosixPath

MAX_BUNDLE_ITEMS = 500


def unique_arcname(name: str, used: set[str]) -> str:
    """Return a basename unique (case-insensitively) within `used`."""
    clean_name = PurePosixPath(name).name
    stem = PurePosixPath(clean_name).stem
    suffix = PurePosixPath(clean_name).suffix
    candidate = clean_name
    counter = 2
    while candidate.casefold() in used:
        candidate = f"{stem} ({counter}){suffix}"
        counter += 1
    used.add(candidate.casefold())
    return candidate


def build_bundle(files: list[Path]) -> Path:
    """Write `files` into a temporary ZIP_STORED archive and return its path.

    PDFs are already compressed, so ZIP_STORED avoids wasting CPU on Raspberry Pi 4.
    The caller is responsible for unlinking the returned file once sent.
    """
    with tempfile.NamedTemporaryFile(
        prefix="paper-hole-bundle-", suffix=".zip", delete=False
    ) as tmp:
        archive_path = Path(tmp.name)
    try:
        used: set[str] = set()
        with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_STORED) as archive:
            for pdf in files:
                archive.write(pdf, arcname=unique_arcname(pdf.name, used))
    except Exception:
        archive_path.unlink(missing_ok=True)
        raise
    return archive_path
