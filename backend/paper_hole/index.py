"""The SQLite index and the folder scan that fills it."""

import hashlib
import logging
import os
import sqlite3
import subprocess
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from .tags import (
    MAX_PAGES,
    RULES_VERSION,
    apply_auto_tags,
    backfill_email_provider_tags,
    classify,
    seed_builtin_tags,
)
from .text import WORD, clean

log = logging.getLogger("uvicorn.error")

TIMEOUT = 60
# Full-text rows are numbered per document, so one document's pages are a range.
PAGES_PER_DOC = 100_000

SCHEMA = """
PRAGMA journal_mode = WAL;
CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT NOT NULL UNIQUE,
    size INTEGER NOT NULL,
    mtime_ns INTEGER NOT NULL,
    state TEXT NOT NULL,
    hash TEXT,
    tags_version INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL DEFAULT 'folder'
);
CREATE TABLE IF NOT EXISTS vault_meta (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    kdf TEXT NOT NULL,
    kdf_params TEXT NOT NULL,
    salt BLOB NOT NULL,
    verifier_nonce BLOB NOT NULL,
    verifier_ct BLOB NOT NULL,
    auto_lock_hours INTEGER,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS email_accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    provider TEXT NOT NULL,
    host TEXT NOT NULL,
    port INTEGER NOT NULL,
    username TEXT NOT NULL,
    password_nonce BLOB NOT NULL,
    password_ct BLOB NOT NULL,
    folders_json TEXT,
    lookback_years INTEGER NOT NULL DEFAULT 2,
    enabled INTEGER NOT NULL DEFAULT 1,
    backfill_done INTEGER NOT NULL DEFAULT 0,
    last_sync_at TEXT,
    last_sync_status TEXT,
    last_sync_error TEXT,
    last_imported_count INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS email_folder_state (
    account_id INTEGER NOT NULL,
    folder TEXT NOT NULL,
    uidvalidity INTEGER NOT NULL,
    last_uid INTEGER NOT NULL DEFAULT 0,
    updated_at INTEGER NOT NULL,
    PRIMARY KEY (account_id, folder)
);
CREATE TABLE IF NOT EXISTS document_email_meta (
    doc_id INTEGER PRIMARY KEY,
    account_id INTEGER NOT NULL,
    folder TEXT NOT NULL,
    uid INTEGER NOT NULL,
    message_id TEXT,
    sender TEXT,
    subject TEXT,
    email_date TEXT,
    original_filename TEXT,
    imported_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS email_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    exclusion_patterns_json TEXT NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS tags (
    slug TEXT PRIMARY KEY,
    label_de TEXT NOT NULL,
    label_en TEXT NOT NULL,
    color TEXT NOT NULL,
    builtin INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS document_tags (
    doc_id INTEGER NOT NULL,
    tag TEXT NOT NULL,
    source TEXT NOT NULL,
    PRIMARY KEY (doc_id, tag)
);
CREATE INDEX IF NOT EXISTS document_tags_tag ON document_tags (tag);
CREATE VIRTUAL TABLE IF NOT EXISTS pages USING fts5(
    text, doc_id UNINDEXED, page UNINDEXED, tokenize = 'trigram remove_diacritics 1'
);
CREATE TABLE IF NOT EXISTS words (id INTEGER PRIMARY KEY, word TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS postings (
    word_id INTEGER NOT NULL,
    doc_id INTEGER NOT NULL,
    page INTEGER NOT NULL,
    PRIMARY KEY (word_id, doc_id, page)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS postings_doc ON postings (doc_id);
"""


@contextmanager
def connect(database: Path) -> Iterator[sqlite3.Connection]:
    """A connection that commits on success and is always closed."""
    db = sqlite3.connect(database, timeout=30)
    db.row_factory = sqlite3.Row
    try:
        with db:
            yield db
    finally:
        db.close()


def create(database: Path) -> None:
    database.parent.mkdir(parents=True, exist_ok=True)
    with connect(database) as db:
        db.executescript(SCHEMA)
        columns = {row["name"] for row in db.execute("PRAGMA table_info(documents)")}
        # An index from before the hashes; the next scan fills them in.
        if "hash" not in columns:
            db.execute("ALTER TABLE documents ADD COLUMN hash TEXT")
        if "tags_version" not in columns:
            db.execute("ALTER TABLE documents ADD COLUMN tags_version INTEGER NOT NULL DEFAULT 0")
        if "source" not in columns:
            db.execute("ALTER TABLE documents ADD COLUMN source TEXT NOT NULL DEFAULT 'folder'")
        seed_builtin_tags(db)
        backfill_email_provider_tags(db)


def _clear_text(db: sqlite3.Connection, doc_id: int) -> None:
    first = doc_id * PAGES_PER_DOC
    db.execute("DELETE FROM pages WHERE rowid BETWEEN ? AND ?", (first, first + PAGES_PER_DOC - 1))
    db.execute("DELETE FROM postings WHERE doc_id = ?", (doc_id,))


def store(
    db: sqlite3.Connection,
    path: str,
    size: int,
    mtime_ns: int,
    pages: list[str] | None,
    content: str | None = None,
    source: str = "folder",
) -> int:
    """Add or replace one document. pages is None if it could not be read.

    content is the hash of the file: documents with the same one are copies.
    """
    texts = [clean(page) for page in pages or []]
    if pages is None:
        state = "error"
    elif any(WORD.search(text) for text in texts):
        state = "ok"
    else:
        state = "no text"
    doc_id = db.execute(
        "INSERT INTO documents (path, size, mtime_ns, state, hash, source) "
        "VALUES (?, ?, ?, ?, ?, ?) "
        "ON CONFLICT (path) DO UPDATE SET size = excluded.size, "
        "mtime_ns = excluded.mtime_ns, state = excluded.state, "
        "hash = excluded.hash, source = excluded.source RETURNING id",
        (path, size, mtime_ns, state, content, source),
    ).fetchone()[0]
    _clear_text(db, doc_id)
    for number, text in enumerate(texts[: PAGES_PER_DOC - 1], start=1):
        db.execute(
            "INSERT INTO pages (rowid, text, doc_id, page) VALUES (?, ?, ?, ?)",
            (doc_id * PAGES_PER_DOC + number, text, doc_id, number),
        )
        words = [(word,) for word in set(WORD.findall(text))]
        db.executemany("INSERT OR IGNORE INTO words (word) VALUES (?)", words)
        db.executemany(
            "INSERT INTO postings (word_id, doc_id, page) "
            "SELECT id, ?, ? FROM words WHERE word = ?",
            [(doc_id, number, word) for (word,) in words],
        )
    apply_auto_tags(db, doc_id, classify(path, texts))
    return doc_id


def remove(db: sqlite3.Connection, doc_id: int) -> None:
    _clear_text(db, doc_id)
    db.execute("DELETE FROM document_tags WHERE doc_id = ?", (doc_id,))
    db.execute("DELETE FROM document_email_meta WHERE doc_id = ?", (doc_id,))
    db.execute("DELETE FROM documents WHERE id = ?", (doc_id,))


def file_hash(pdf: Path) -> str | None:
    """The same for files with the same bytes; None for an unreadable file."""
    try:
        with pdf.open("rb") as file:
            return hashlib.file_digest(file, "sha256").hexdigest()
    except OSError:
        return None


def extract_pages(pdf: Path) -> list[str] | None:
    """Text of each page, or None for a broken or locked file."""
    try:
        result = subprocess.run(
            ["pdftotext", "-enc", "UTF-8", str(pdf), "-"],
            capture_output=True,
            timeout=TIMEOUT,
            check=True,
        )
    except (subprocess.SubprocessError, OSError):
        return None
    # pdftotext ends every page with a form feed.
    return result.stdout.decode("utf-8", errors="replace").split("\f")[:-1]


def render_thumbnail(pdf: Path, target: Path) -> None:
    """First page as a small JPEG; a file that cannot be drawn gets none."""
    target.unlink(missing_ok=True)
    try:
        subprocess.run(
            ["pdftoppm", "-f", "1", "-l", "1", "-singlefile", "-jpeg", "-scale-to", "200"]
            + [str(pdf), str(target.with_suffix(""))],
            capture_output=True,
            timeout=TIMEOUT,
            check=True,
        )
    except (subprocess.SubprocessError, OSError):
        target.unlink(missing_ok=True)


def find_pdfs(root: Path) -> tuple[dict[str, os.stat_result], list[str]]:
    """Regular files ending in .pdf below root, and the folders that failed."""
    found: dict[str, os.stat_result] = {}
    errors: list[str] = []
    for folder, _, names in os.walk(root, onerror=lambda error: errors.append(str(error))):
        for name in names:
            if not name.lower().endswith(".pdf"):
                continue
            path = Path(folder, name)
            try:
                if not path.is_symlink():
                    found[path.relative_to(root).as_posix()] = path.stat()
            except OSError as error:
                errors.append(str(error))
    return found, errors


class Scanner:
    """Brings the index in line with the folder, one file at a time."""

    def __init__(self, root: Path, data: Path, interval: float = 0) -> None:
        self.root = root
        self.database = data / "index.sqlite"
        self.thumbs = data / "thumbs"
        self._interval = max(0.0, float(interval))
        self._stop = threading.Event()
        self._timer_thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._again = False
        self._status = {
            "running": False,
            "done": 0,
            "total": 0,
            "error": None,
            "finished": 0,
            "revision": 0,
        }
        create(self.database)
        self.thumbs.mkdir(exist_ok=True)

    def thumbnail(self, doc_id: int) -> Path:
        return self.thumbs / f"{doc_id}.jpg"

    def status(self) -> dict:
        with self._lock:
            return dict(self._status)

    def bump_revision(self) -> None:
        with self._lock:
            self._status["revision"] += 1

    def start(self) -> None:
        """Scan in the background; during a scan, once more after it."""
        with self._lock:
            if self._status["running"]:
                self._again = True
                return
            self._status.update(running=True, done=0, total=0, error=None)
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()

    def start_periodic(self) -> None:
        """Trigger a background scan every interval seconds until stop()."""
        if self._interval <= 0 or self._timer_thread is not None:
            return
        self._stop.clear()
        self._timer_thread = threading.Thread(target=self._periodic, daemon=True)
        self._timer_thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._timer_thread is not None:
            self._timer_thread.join(timeout=5)

    def _periodic(self) -> None:
        while not self._stop.wait(self._interval):
            self.start()

    def wait(self) -> None:
        if self._thread:
            self._thread.join()

    def _update(self, **values) -> None:
        with self._lock:
            self._status.update(values)

    def _run(self) -> None:
        while True:
            try:
                self._scan()
            except Exception:
                log.exception("scan failed")
                self._update(error="failed")
            with self._lock:
                self._status["finished"] += 1
                if not self._again:
                    self._status["running"] = False
                    return
                self._again = False
                self._status.update(done=0, total=0, error=None)

    def _scan(self) -> None:
        if not self.root.is_dir():
            self._update(error="no folder")
            return
        found, errors = find_pdfs(self.root)
        removed = False
        with connect(self.database) as db:
            known = {
                row["path"]: row
                for row in db.execute("SELECT * FROM documents WHERE source = 'folder'")
            }
            # A folder that could not be listed must not empty the index.
            if errors:
                log.warning("%d folders or files could not be read", len(errors))
                self._update(error="folders")
            else:
                missing = known.keys() - found.keys()
                for path in missing:
                    remove(db, known[path]["id"])
                    self.thumbnail(known[path]["id"]).unlink(missing_ok=True)
                removed = bool(missing)
        if removed:
            with self._lock:
                self._status["revision"] += 1
        todo = sorted(
            path
            for path, stat in found.items()
            if path not in known
            or known[path]["hash"] is None
            or (known[path]["size"], known[path]["mtime_ns"]) != (stat.st_size, stat.st_mtime_ns)
        )
        self._update(total=len(todo))
        for done, path in enumerate(todo, start=1):
            indexed = False
            try:
                self._index(path, found[path])
                indexed = True
            except Exception:
                # The file name is private and stays out of the log.
                log.exception("one document could not be indexed")
                self._update(error="documents")
            with self._lock:
                self._status["done"] = done
                if indexed:
                    self._status["revision"] += 1
        with connect(self.database) as db:
            db.execute("DELETE FROM words WHERE id NOT IN (SELECT word_id FROM postings)")
            outdated = db.execute(
                "SELECT id, path FROM documents WHERE tags_version < ?",
                (RULES_VERSION,),
            ).fetchall()
            retagged = 0
            for row in outdated:
                first = row["id"] * PAGES_PER_DOC
                page_rows = db.execute(
                    "SELECT text FROM pages WHERE rowid BETWEEN ? AND ? ORDER BY rowid LIMIT ?",
                    (first, first + PAGES_PER_DOC - 1, MAX_PAGES),
                ).fetchall()
                texts = [page["text"] for page in page_rows]
                if apply_auto_tags(db, row["id"], classify(row["path"], texts)):
                    retagged += 1
        if retagged:
            self.bump_revision()

    def _index(self, path: str, stat: os.stat_result) -> None:
        pdf = self.root / path
        pages = extract_pages(pdf)
        content = file_hash(pdf)
        with connect(self.database) as db:
            doc_id = store(db, path, stat.st_size, stat.st_mtime_ns, pages, content)
            render_thumbnail(pdf, self.thumbnail(doc_id))
