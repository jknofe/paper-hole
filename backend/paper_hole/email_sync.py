"""IMAP email PDF sync lifecycle, deduplication, and PaperHole ingestion."""

import contextlib
import imaplib
import json
import logging
import os
import re
import sqlite3
import tempfile
import threading
import time
from collections import deque
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from . import index
from .email_filter import (
    DEFAULT_EXCLUSION_PATTERNS,
    DEFAULT_KEEP_PATTERNS,
    extract_pdf_attachments,
    sanitize_filename,
)
from .imap_client import (
    PROVIDERS,
    ImapError,
    connect_imap,
    fetch_raw_message,
    list_folders,
    resolve_folders,
    search_uids,
    select_readonly,
)
from .tags import apply_provider_tag, sync_account_provider_tags
from .vault import ACCOUNT_PASSWORD_AAD, CredentialVault, VaultLockedError

log = logging.getLogger("uvicorn.error")

DEFAULT_LOOKBACK_YEARS = 2
MAX_LOOKBACK_YEARS = 20
DEFAULT_SYNC_INTERVAL = 86400.0
MAX_LOG_ENTRIES = 500
MAX_LOG_LENGTH = 300
PROGRESS_LOG_EVERY = 25
_LOG_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]+")
_PDF_SKIP_REASONS = frozenset({"invalid_pdf_header", "too_large", "empty_payload"})


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _normalize_patterns(patterns: list[str] | tuple[str, ...]) -> list[str]:
    seen: set[str] = set()
    cleaned: list[str] = []
    for raw in patterns:
        value = raw.strip()
        if value and value.casefold() not in seen:
            cleaned.append(value)
            seen.add(value.casefold())
    return cleaned


def _normalize_folders(folders: list[str] | None) -> list[str] | None:
    if folders is None:
        return None
    cleaned = [folder.strip() for folder in folders if folder.strip()]
    return list(dict.fromkeys(cleaned)) or None


def _imported_counts_by_account(db: sqlite3.Connection) -> dict[int, int]:
    rows = db.execute(
        "SELECT m.account_id, COUNT(*) AS cnt "
        "FROM document_email_meta m JOIN documents d ON d.id = m.doc_id "
        "GROUP BY m.account_id"
    ).fetchall()
    return {int(row["account_id"]): int(row["cnt"]) for row in rows}


def _account_dict(row: sqlite3.Row, total_imported_count: int = 0) -> dict[str, Any]:
    """Serialize an account row without any encrypted password columns."""
    folders_raw = row["folders_json"]
    folders = json.loads(folders_raw) if folders_raw else None
    return {
        "id": row["id"],
        "name": row["name"],
        "provider": row["provider"],
        "host": row["host"],
        "port": row["port"],
        "username": row["username"],
        "folders": folders,
        "lookback_years": row["lookback_years"],
        "enabled": bool(row["enabled"]),
        "backfill_done": bool(row["backfill_done"]),
        "last_sync_at": row["last_sync_at"],
        "last_sync_status": row["last_sync_status"],
        "last_sync_error": row["last_sync_error"],
        "last_imported_count": row["last_imported_count"],
        "total_imported_count": int(total_imported_count),
        "has_password": bool(row["password_nonce"] and row["password_ct"]),
        "created_at": row["created_at"],
    }


def _resolve_provider_endpoint(provider: str, host: str, port: int | None) -> tuple[str, int]:
    prov = provider.strip().lower()
    if prov not in PROVIDERS:
        raise ValueError("provider must be gmail, icloud, or custom")
    preset = PROVIDERS[prov]
    resolved_host = host.strip() or preset["host"]
    if not resolved_host:
        raise ValueError("IMAP host is required")
    resolved_port = int(port) if port is not None else int(preset["port"])
    if resolved_port < 1 or resolved_port > 65535:
        raise ValueError("port must be between 1 and 65535")
    return resolved_host, resolved_port


def _validate_lookback(lookback_years: int) -> int:
    if (
        isinstance(lookback_years, bool)
        or not isinstance(lookback_years, int)
        or lookback_years < 1
        or lookback_years > MAX_LOOKBACK_YEARS
    ):
        raise ValueError(f"lookback_years must be between 1 and {MAX_LOOKBACK_YEARS}")
    return lookback_years


def _safe_logout(conn: Any) -> None:
    with contextlib.suppress(Exception):
        conn.logout()


class EmailSyncService:
    """Manages IMAP accounts, background daily sync, and PDF ingestion."""

    def __init__(
        self,
        database: Path,
        email_pdf_dir: Path,
        thumbs_dir: Path,
        scanner: index.Scanner,
        vault: CredentialVault,
        *,
        sync_interval: float = 0,
        imap_factory: Callable[..., Any] = imaplib.IMAP4_SSL,
    ) -> None:
        self.database = database
        self.email_pdf_dir = email_pdf_dir
        self.thumbs_dir = thumbs_dir
        self.scanner = scanner
        self.vault = vault
        self._sync_interval = max(0.0, float(sync_interval))
        self._imap_factory = imap_factory
        self._stop = threading.Event()
        self._timer_thread: threading.Thread | None = None
        self._sync_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._sync_thread: threading.Thread | None = None
        self._pending_backfills: list[int] = []
        self._logs: deque[dict[str, Any]] = deque(maxlen=MAX_LOG_ENTRIES)
        self._log_seq = 0
        self._status: dict[str, Any] = {
            "running": False,
            "last_status": None,
            "last_run_at": None,
            "last_trigger": None,
            "imported": 0,
            "duplicates": 0,
            "skipped": 0,
            "uidvalidity_resets": 0,
            "current_account_id": None,
            "current_folder": None,
            "folder_checked": 0,
            "folder_total": 0,
            "errors": [],
        }
        self.email_pdf_dir.mkdir(parents=True, exist_ok=True)
        self.thumbs_dir.mkdir(parents=True, exist_ok=True)

    def status(self) -> dict[str, Any]:
        with self._state_lock:
            result = dict(self._status)
            result["errors"] = list(self._status["errors"])
            result["sync_interval_seconds"] = self._sync_interval
            return result

    def _set_status(self, **values: Any) -> None:
        with self._state_lock:
            self._status.update(values)

    def _log(self, message: str, level: str = "info") -> None:
        clean = _LOG_CTRL_RE.sub(" ", message).strip()
        if not clean:
            return
        if len(clean) > MAX_LOG_LENGTH:
            clean = clean[: MAX_LOG_LENGTH - 1].rstrip() + "…"
        with self._state_lock:
            self._log_seq += 1
            self._logs.append(
                {
                    "seq": self._log_seq,
                    "ts": _now_iso(),
                    "level": level,
                    "message": clean,
                }
            )

    def get_logs(self, after: int = 0, limit: int = MAX_LOG_ENTRIES) -> dict[str, Any]:
        capped = max(1, min(int(limit), MAX_LOG_ENTRIES))
        cursor = max(0, int(after))
        with self._state_lock:
            oldest_seq = self._logs[0]["seq"] if self._logs else self._log_seq + 1
            entries = [dict(entry) for entry in self._logs if entry["seq"] > cursor][:capped]
            return {
                "entries": entries,
                "next_seq": self._log_seq,
                "oldest_seq": oldest_seq,
                "running": bool(self._status["running"]),
            }

    def clear_logs(self) -> dict[str, Any]:
        with self._state_lock:
            self._logs.clear()
            return {"cleared": True, "next_seq": self._log_seq}

    def notify_vault_reset(self) -> None:
        self._log(
            "Vault reset: master password and saved email passwords cleared "
            "(accounts and sync progress kept)",
            level="warn",
        )

    def get_settings(self) -> dict[str, Any]:
        with index.connect(self.database) as db:
            row = db.execute(
                "SELECT exclusion_patterns_json FROM email_settings WHERE id = 1"
            ).fetchone()
        if row:
            patterns = json.loads(row["exclusion_patterns_json"])
        else:
            patterns = list(DEFAULT_EXCLUSION_PATTERNS)
        return {
            "exclusion_patterns": patterns,
            "default_exclusion_patterns": list(DEFAULT_EXCLUSION_PATTERNS),
            "keep_patterns": list(DEFAULT_KEEP_PATTERNS),
        }

    def update_settings(self, exclusion_patterns: list[str]) -> dict[str, Any]:
        cleaned = _normalize_patterns(exclusion_patterns)
        with index.connect(self.database) as db:
            db.execute(
                "INSERT INTO email_settings (id, exclusion_patterns_json, updated_at) "
                "VALUES (1, ?, ?) "
                "ON CONFLICT (id) DO UPDATE SET "
                "exclusion_patterns_json = excluded.exclusion_patterns_json, "
                "updated_at = excluded.updated_at",
                (json.dumps(cleaned), int(time.time())),
            )
        return self.get_settings()

    def list_accounts(self) -> list[dict[str, Any]]:
        with index.connect(self.database) as db:
            rows = db.execute("SELECT * FROM email_accounts ORDER BY id").fetchall()
            counts = _imported_counts_by_account(db)
        return [_account_dict(row, counts.get(int(row["id"]), 0)) for row in rows]

    def get_account(self, account_id: int) -> dict[str, Any] | None:
        with index.connect(self.database) as db:
            row = db.execute("SELECT * FROM email_accounts WHERE id = ?", (account_id,)).fetchone()
            if row is None:
                return None
            counts = _imported_counts_by_account(db)
        return _account_dict(row, counts.get(int(row["id"]), 0))

    def add_account(
        self,
        *,
        name: str,
        provider: str,
        username: str,
        password: str,
        host: str = "",
        port: int | None = None,
        folders: list[str] | None = None,
        lookback_years: int = DEFAULT_LOOKBACK_YEARS,
        enabled: bool = True,
        trigger_backfill: bool = True,
    ) -> dict[str, Any]:
        if not self.vault.is_unlocked():
            raise VaultLockedError("Vault is locked")
        prov = provider.strip().lower()
        resolved_host, resolved_port = _resolve_provider_endpoint(prov, host, port)
        clean_user = username.strip()
        if not clean_user:
            raise ValueError("username is required")
        if not password:
            raise ValueError("password is required")
        clean_name = name.strip() or clean_user
        clean_lookback = _validate_lookback(lookback_years)
        clean_folders = _normalize_folders(folders)

        with self.vault.acquire():
            if not self.vault.is_unlocked():
                raise VaultLockedError("Vault is locked")
            nonce, ciphertext = self.vault.encrypt_secret(password, aad=ACCOUNT_PASSWORD_AAD)
            with index.connect(self.database) as db:
                cur = db.execute(
                    "INSERT INTO email_accounts "
                    "(name, provider, host, port, username, password_nonce, password_ct, "
                    "folders_json, lookback_years, enabled, backfill_done, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)",
                    (
                        clean_name,
                        prov,
                        resolved_host,
                        resolved_port,
                        clean_user,
                        nonce,
                        ciphertext,
                        json.dumps(clean_folders) if clean_folders else None,
                        clean_lookback,
                        1 if enabled else 0,
                        int(time.time()),
                    ),
                )
                account_id = int(cur.lastrowid)
                row = db.execute(
                    "SELECT * FROM email_accounts WHERE id = ?", (account_id,)
                ).fetchone()
                total_count = _imported_counts_by_account(db).get(account_id, 0)
        account = _account_dict(row, total_count)
        if trigger_backfill and enabled:
            with contextlib.suppress(VaultLockedError):
                self.start_sync(account_id=account_id, trigger="backfill")
        return account

    def update_account(
        self,
        account_id: int,
        *,
        name: str | None = None,
        provider: str | None = None,
        host: str | None = None,
        port: int | None = None,
        username: str | None = None,
        password: str | None = None,
        folders: list[str] | None = None,
        lookback_years: int | None = None,
        enabled: bool | None = None,
    ) -> dict[str, Any] | None:
        tags_changed = False
        with self.vault.acquire():
            if not self.vault.is_unlocked():
                raise VaultLockedError("Vault is locked")
            with index.connect(self.database) as db:
                existing = db.execute(
                    "SELECT * FROM email_accounts WHERE id = ?", (account_id,)
                ).fetchone()
            if existing is None:
                return None

            next_provider = (
                (provider if provider is not None else existing["provider"]).strip().lower()
            )
            provider_changed = next_provider != existing["provider"]
            if host is not None:
                raw_host = host
            elif provider_changed and next_provider in ("gmail", "icloud"):
                raw_host = ""
            else:
                raw_host = existing["host"]
            if port is not None:
                raw_port = port
            elif provider_changed and next_provider in ("gmail", "icloud"):
                raw_port = None
            else:
                raw_port = existing["port"]
            next_host, next_port = _resolve_provider_endpoint(next_provider, raw_host, raw_port)
            next_username = (username if username is not None else existing["username"]).strip()
            if not next_username:
                raise ValueError("username is required")
            next_name = (name if name is not None else existing["name"]).strip() or next_username
            next_lookback = _validate_lookback(
                lookback_years if lookback_years is not None else existing["lookback_years"]
            )
            next_enabled = bool(enabled) if enabled is not None else bool(existing["enabled"])

            if folders is not None:
                norm_folders = _normalize_folders(folders)
                next_folders_json = json.dumps(norm_folders) if norm_folders else None
            else:
                next_folders_json = existing["folders_json"]

            next_nonce = existing["password_nonce"]
            next_ct = existing["password_ct"]
            next_status = existing["last_sync_status"]
            next_error = existing["last_sync_error"]
            if password is not None and password != "":
                next_nonce, next_ct = self.vault.encrypt_secret(password, aad=ACCOUNT_PASSWORD_AAD)
                if next_status in ("password_missing", "vault_locked"):
                    next_status = None
                    next_error = None

            with index.connect(self.database) as db:
                db.execute(
                    "UPDATE email_accounts SET "
                    "name = ?, provider = ?, host = ?, port = ?, username = ?, "
                    "password_nonce = ?, password_ct = ?, folders_json = ?, "
                    "lookback_years = ?, enabled = ?, last_sync_status = ?, "
                    "last_sync_error = ? WHERE id = ?",
                    (
                        next_name,
                        next_provider,
                        next_host,
                        next_port,
                        next_username,
                        next_nonce,
                        next_ct,
                        next_folders_json,
                        next_lookback,
                        1 if next_enabled else 0,
                        next_status,
                        next_error,
                        account_id,
                    ),
                )
                if provider_changed:
                    tags_changed = sync_account_provider_tags(db, account_id, next_provider)
                row = db.execute(
                    "SELECT * FROM email_accounts WHERE id = ?", (account_id,)
                ).fetchone()
                total_count = _imported_counts_by_account(db).get(account_id, 0)
        if tags_changed:
            self.scanner.bump_revision()
        return _account_dict(row, total_count)

    def delete_account(self, account_id: int) -> bool:
        with index.connect(self.database) as db:
            db.execute("DELETE FROM email_folder_state WHERE account_id = ?", (account_id,))
            cur = db.execute("DELETE FROM email_accounts WHERE id = ?", (account_id,))
            return cur.rowcount > 0

    def test_connection_params(
        self,
        *,
        provider: str,
        username: str,
        password: str,
        host: str = "",
        port: int | None = None,
        folders: list[str] | None = None,
    ) -> dict[str, Any]:
        prov = provider.strip().lower()
        resolved_host, resolved_port = _resolve_provider_endpoint(prov, host, port)
        clean_user = username.strip()
        if not clean_user:
            raise ValueError("username is required")
        if not password:
            raise ValueError("password is required")
        self._log(f"Test connection -> {resolved_host}:{resolved_port} ({prov})")
        try:
            conn = connect_imap(
                resolved_host,
                resolved_port,
                clean_user,
                password,
                imap_factory=self._imap_factory,
            )
        except ImapError as exc:
            self._log(f"Test connection failed: {exc}", level="error")
            raise
        try:
            listed = list_folders(conn)
            selected = resolve_folders(listed, prov, _normalize_folders(folders))
            preview = ", ".join(selected[:5])
            if len(selected) > 5:
                preview += f", +{len(selected) - 5} more"
            self._log(f"Test connection OK: {len(selected)} folder(s) ({preview})", level="ok")
            return {"ok": True, "folders": selected, "folder_count": len(selected)}
        except ImapError as exc:
            self._log(f"Test connection failed: {exc}", level="error")
            raise
        finally:
            _safe_logout(conn)

    def test_account(
        self,
        account_id: int,
        *,
        provider: str | None = None,
        host: str | None = None,
        port: int | None = None,
        username: str | None = None,
        folders: list[str] | None = None,
    ) -> dict[str, Any] | None:
        if not self.vault.is_unlocked():
            raise VaultLockedError("Vault is locked")
        with index.connect(self.database) as db:
            row = db.execute("SELECT * FROM email_accounts WHERE id = ?", (account_id,)).fetchone()
        if row is None:
            return None
        if not row["password_nonce"] or not row["password_ct"]:
            self._log(
                f"Test connection skipped for {row['name']}: app-specific password missing",
                level="warn",
            )
            raise ValueError("app-specific password required — edit account first")
        password = self.vault.decrypt_secret(
            row["password_nonce"], row["password_ct"], aad=ACCOUNT_PASSWORD_AAD
        )
        next_provider = (provider if provider is not None else row["provider"]).strip().lower()
        provider_changed = next_provider != row["provider"]
        if host is not None:
            raw_host = host
        elif provider_changed and next_provider in ("gmail", "icloud"):
            raw_host = ""
        else:
            raw_host = row["host"]
        if port is not None:
            raw_port = port
        elif provider_changed and next_provider in ("gmail", "icloud"):
            raw_port = None
        else:
            raw_port = row["port"]
        next_username = username if username is not None else row["username"]
        if folders is not None:
            next_folders = folders
        else:
            next_folders = json.loads(row["folders_json"]) if row["folders_json"] else None
        return self.test_connection_params(
            provider=next_provider,
            username=next_username,
            password=password,
            host=raw_host,
            port=raw_port,
            folders=next_folders,
        )

    def start_periodic(self) -> None:
        if self._sync_interval <= 0 or self._timer_thread is not None:
            return
        self._stop.clear()
        self._timer_thread = threading.Thread(target=self._periodic, daemon=True)
        self._timer_thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._timer_thread is not None:
            self._timer_thread.join(timeout=5)
            self._timer_thread = None
        self.wait(timeout=5)

    def wait(self, timeout: float | None = None) -> None:
        thread = self._sync_thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=timeout)

    def _periodic(self) -> None:
        while not self._stop.wait(self._sync_interval):
            try:
                self.sync_all(trigger="scheduled")
            except Exception:
                log.exception("scheduled email sync failed")

    def start_sync(self, account_id: int | None = None, *, trigger: str = "manual") -> dict:
        if not self.vault.is_unlocked():
            self._mark_vault_locked(trigger, account_id=account_id)
            raise VaultLockedError("Vault is locked")
        with self._state_lock:
            if self._status["running"]:
                if (
                    trigger == "backfill"
                    and account_id is not None
                    and account_id not in self._pending_backfills
                ):
                    self._pending_backfills.append(account_id)
                return dict(self._status)
            self._status.update(
                running=True,
                last_status="running",
                last_trigger=trigger,
                imported=0,
                duplicates=0,
                skipped=0,
                uidvalidity_resets=0,
                current_account_id=account_id,
                current_folder=None,
                folder_checked=0,
                folder_total=0,
                errors=[],
            )
            self._sync_thread = threading.Thread(
                target=self._run_sync_thread, args=(account_id, trigger), daemon=True
            )
            self._sync_thread.start()
            return dict(self._status)

    def _run_sync_thread(self, account_id: int | None, trigger: str) -> None:
        try:
            if account_id is not None:
                self.sync_account(account_id, trigger=trigger)
            else:
                self.sync_all(trigger=trigger)
            while True:
                with self._state_lock:
                    if not self._pending_backfills:
                        break
                    next_id = self._pending_backfills.pop(0)
                if not self.vault.is_unlocked():
                    self._mark_vault_locked("backfill", account_id=next_id)
                    continue
                self.sync_account(next_id, trigger="backfill")
        except Exception:
            log.exception("background email sync failed")
            self._set_status(
                running=False,
                last_status="error",
                last_run_at=_now_iso(),
                current_account_id=None,
                current_folder=None,
                folder_checked=0,
                folder_total=0,
            )

    def _mark_vault_locked(self, trigger: str, account_id: int | None = None) -> dict[str, Any]:
        now = _now_iso()
        with index.connect(self.database) as db:
            if account_id is not None:
                db.execute(
                    "UPDATE email_accounts SET last_sync_status = 'vault_locked', "
                    "last_sync_error = 'vault_locked' WHERE id = ?",
                    (account_id,),
                )
            else:
                db.execute(
                    "UPDATE email_accounts SET last_sync_status = 'vault_locked', "
                    "last_sync_error = 'vault_locked' WHERE enabled = 1"
                )
        summary = {
            "status": "vault_locked",
            "imported": 0,
            "duplicates": 0,
            "skipped": 0,
            "uidvalidity_resets": 0,
            "errors": [],
        }
        self._set_status(
            running=False,
            last_status="vault_locked",
            last_run_at=now,
            last_trigger=trigger,
            imported=0,
            duplicates=0,
            skipped=0,
            uidvalidity_resets=0,
            current_account_id=None,
            current_folder=None,
            folder_checked=0,
            folder_total=0,
            errors=[],
        )
        self._log(f"Sync skipped ({trigger}): vault is locked", level="warn")
        return summary

    def sync_all(self, *, trigger: str = "scheduled") -> dict[str, Any]:
        if not self.vault.is_unlocked():
            return self._mark_vault_locked(trigger)

        with self._sync_lock:
            self._set_status(
                running=True,
                last_status="running",
                last_trigger=trigger,
                imported=0,
                duplicates=0,
                skipped=0,
                uidvalidity_resets=0,
                current_account_id=None,
                current_folder=None,
                folder_checked=0,
                folder_total=0,
                errors=[],
            )
            self._log(f"Sync started ({trigger})")
            totals = {
                "status": "ok",
                "imported": 0,
                "duplicates": 0,
                "skipped": 0,
                "uidvalidity_resets": 0,
                "errors": [],
            }
            live_totals = {"imported": 0, "duplicates": 0, "skipped": 0}
            try:
                with index.connect(self.database) as db:
                    account_ids = [
                        row["id"]
                        for row in db.execute(
                            "SELECT id FROM email_accounts WHERE enabled = 1 ORDER BY id"
                        ).fetchall()
                    ]
                saw_ok = False
                saw_missing = False
                for account_id in account_ids:
                    if not self.vault.is_unlocked():
                        totals["status"] = "vault_locked"
                        break
                    result = self._sync_one_locked(account_id, live_totals=live_totals)
                    totals["imported"] += result["imported"]
                    totals["duplicates"] += result["duplicates"]
                    totals["skipped"] += result["skipped"]
                    totals["uidvalidity_resets"] += result["uidvalidity_resets"]
                    if result["status"] == "vault_locked":
                        totals["status"] = "vault_locked"
                        break
                    if result["status"] == "password_missing":
                        saw_missing = True
                        continue
                    if result["status"] == "ok":
                        saw_ok = True
                    if result["errors"]:
                        totals["errors"].extend(result["errors"])
                        if totals["status"] == "ok":
                            totals["status"] = "error"
                if totals["status"] == "ok" and saw_missing and not saw_ok and not totals["errors"]:
                    totals["status"] = "password_missing"
            except Exception as exc:
                totals["status"] = "error"
                totals["errors"].append(f"sync failed: {type(exc).__name__}")
                self._log(f"Sync aborted: {type(exc).__name__}", level="error")
                raise
            finally:
                fin_level = (
                    "ok"
                    if totals["status"] == "ok"
                    else (
                        "warn"
                        if totals["status"] in ("vault_locked", "password_missing")
                        else "error"
                    )
                )
                self._log(
                    f"Sync finished ({totals['status']}): +{totals['imported']} imported, "
                    f"{totals['duplicates']} duplicates, {totals['skipped']} skipped",
                    level=fin_level,
                )
                self._set_status(
                    running=False,
                    last_status=totals["status"],
                    last_run_at=_now_iso(),
                    last_trigger=trigger,
                    imported=totals["imported"],
                    duplicates=totals["duplicates"],
                    skipped=totals["skipped"],
                    uidvalidity_resets=totals["uidvalidity_resets"],
                    current_account_id=None,
                    current_folder=None,
                    folder_checked=0,
                    folder_total=0,
                    errors=list(totals["errors"]),
                )
            return totals

    def sync_account(self, account_id: int, *, trigger: str = "manual") -> dict[str, Any]:
        if not self.vault.is_unlocked():
            return self._mark_vault_locked(trigger, account_id=account_id)

        with self._sync_lock:
            self._set_status(
                running=True,
                last_status="running",
                last_trigger=trigger,
                imported=0,
                duplicates=0,
                skipped=0,
                uidvalidity_resets=0,
                current_account_id=account_id,
                current_folder=None,
                folder_checked=0,
                folder_total=0,
                errors=[],
            )
            self._log(f"Sync started ({trigger})")
            result: dict[str, Any] = {
                "status": "error",
                "imported": 0,
                "duplicates": 0,
                "skipped": 0,
                "uidvalidity_resets": 0,
                "errors": [],
            }
            live_totals = {"imported": 0, "duplicates": 0, "skipped": 0}
            try:
                result = self._sync_one_locked(account_id, live_totals=live_totals)
            except Exception as exc:
                result["status"] = "error"
                result["errors"].append(f"sync failed: {type(exc).__name__}")
                self._log(f"Sync aborted: {type(exc).__name__}", level="error")
                raise
            finally:
                fin_level = (
                    "ok"
                    if result["status"] == "ok"
                    else (
                        "warn"
                        if result["status"] in ("vault_locked", "password_missing")
                        else "error"
                    )
                )
                self._log(
                    f"Sync finished ({result['status']}): +{result['imported']} imported, "
                    f"{result['duplicates']} duplicates, {result['skipped']} skipped",
                    level=fin_level,
                )
                self._set_status(
                    running=False,
                    last_status=result["status"],
                    last_run_at=_now_iso(),
                    last_trigger=trigger,
                    imported=result["imported"],
                    duplicates=result["duplicates"],
                    skipped=result["skipped"],
                    uidvalidity_resets=result["uidvalidity_resets"],
                    current_account_id=None,
                    current_folder=None,
                    folder_checked=0,
                    folder_total=0,
                    errors=list(result["errors"]),
                )
            return result

    def _sync_one_locked(
        self, account_id: int, *, live_totals: dict[str, int] | None = None
    ) -> dict[str, Any]:
        result: dict[str, Any] = {
            "status": "ok",
            "imported": 0,
            "duplicates": 0,
            "skipped": 0,
            "uidvalidity_resets": 0,
            "errors": [],
        }
        with index.connect(self.database) as db:
            account = db.execute(
                "SELECT * FROM email_accounts WHERE id = ?", (account_id,)
            ).fetchone()
        if account is None:
            result["status"] = "error"
            result["errors"].append(f"account {account_id} not found")
            self._log(f"! Account {account_id} not found", level="error")
            return result

        if not account["password_nonce"] or not account["password_ct"]:
            self._log(
                f"Account {account['name']}: skipped "
                "(app-specific password required — edit account)",
                level="warn",
            )
            with index.connect(self.database) as db:
                db.execute(
                    "UPDATE email_accounts SET last_sync_status = 'password_missing', "
                    "last_sync_error = NULL WHERE id = ?",
                    (account_id,),
                )
            result["status"] = "password_missing"
            return result

        try:
            password = self.vault.decrypt_secret(
                account["password_nonce"], account["password_ct"], aad=ACCOUNT_PASSWORD_AAD
            )
        except VaultLockedError:
            self._mark_vault_locked("sync", account_id=account_id)
            result["status"] = "vault_locked"
            return result

        exclusion_patterns = self.get_settings()["exclusion_patterns"]
        custom_folders = json.loads(account["folders_json"]) if account["folders_json"] else None
        lookback_date = (datetime.now(UTC) - timedelta(days=365 * account["lookback_years"])).date()
        conn: Any = None
        acc_label = account["name"]
        self._set_status(
            current_account_id=account_id,
            current_folder=None,
            folder_checked=0,
            folder_total=0,
        )
        self._log(
            f"Account {acc_label} ({account['provider']} · "
            f"{account['host']}:{account['port']}): connecting…"
        )
        try:
            conn = connect_imap(
                account["host"],
                account["port"],
                account["username"],
                password,
                imap_factory=self._imap_factory,
            )
            listed = list_folders(conn)
            folders = resolve_folders(listed, account["provider"], custom_folders)
            self._log(f"Account {acc_label}: scanning {len(folders)} folder(s)")
            for folder in folders:
                try:
                    self._sync_folder(
                        conn,
                        account_id,
                        folder,
                        lookback_date,
                        exclusion_patterns,
                        result,
                        live_totals=live_totals,
                        provider=account["provider"],
                    )
                except ImapError as exc:
                    log.warning(
                        "email folder %s failed for account %d: %s", folder, account_id, exc
                    )
                    self._log(f"! {acc_label} [{folder}]: {exc}", level="error")
                    result["status"] = "error"
                    result["errors"].append(str(exc))
        except ImapError as exc:
            log.warning("email sync failed for account %d: %s", account_id, exc)
            self._log(f"! {acc_label}: {exc}", level="error")
            result["status"] = "error"
            result["errors"].append(str(exc))
        except Exception as exc:
            log.warning("email sync unexpected error for account %d: %s", account_id, type(exc))
            self._log(f"! {acc_label}: sync failed ({type(exc).__name__})", level="error")
            result["status"] = "error"
            result["errors"].append(f"sync failed: {type(exc).__name__}")
        finally:
            if conn is not None:
                _safe_logout(conn)

        now_iso = _now_iso()
        error_text = "; ".join(result["errors"]) if result["errors"] else None
        with index.connect(self.database) as db:
            db.execute(
                "UPDATE email_accounts SET "
                "backfill_done = CASE WHEN ? = 'ok' THEN 1 ELSE backfill_done END, "
                "last_sync_at = ?, last_sync_status = ?, last_sync_error = ?, "
                "last_imported_count = ? WHERE id = ?",
                (
                    result["status"],
                    now_iso,
                    result["status"],
                    error_text,
                    result["imported"],
                    account_id,
                ),
            )
        return result

    def _sync_folder(
        self,
        conn: Any,
        account_id: int,
        folder: str,
        lookback_date: Any,
        exclusion_patterns: list[str],
        result: dict[str, Any],
        *,
        live_totals: dict[str, int] | None = None,
        provider: str = "",
    ) -> None:
        uidvalidity = select_readonly(conn, folder)
        with index.connect(self.database) as db:
            state = db.execute(
                "SELECT uidvalidity, last_uid FROM email_folder_state "
                "WHERE account_id = ? AND folder = ?",
                (account_id, folder),
            ).fetchone()

        if state is None:
            last_uid = 0
            uids = search_uids(conn, since_date=lookback_date)
            self._log(
                f"Folder {folder} (UIDVALIDITY {uidvalidity}): "
                f"lookback since {lookback_date.isoformat()} -> {len(uids)} message(s)"
            )
        elif int(state["uidvalidity"]) != uidvalidity:
            # UIDVALIDITY changed: reset cursor and fall back to lookback window.
            result["uidvalidity_resets"] += 1
            last_uid = 0
            self._save_folder_state(account_id, folder, uidvalidity, 0)
            uids = search_uids(conn, since_date=lookback_date)
            self._log(
                f"Folder {folder}: UIDVALIDITY changed ({state['uidvalidity']} -> {uidvalidity}), "
                f"fallback since {lookback_date.isoformat()} -> {len(uids)} message(s)",
                level="warn",
            )
        else:
            last_uid = int(state["last_uid"])
            if last_uid == 0:
                uids = search_uids(conn, since_date=lookback_date)
                self._log(
                    f"Folder {folder} (UIDVALIDITY {uidvalidity}): "
                    f"lookback since {lookback_date.isoformat()} -> {len(uids)} message(s)"
                )
            else:
                uids = search_uids(conn, min_uid=last_uid)
                self._log(
                    f"Folder {folder} (UIDVALIDITY {uidvalidity}): "
                    f"incremental UID > {last_uid} -> {len(uids)} new message(s)"
                )

        total_uids = len(uids)
        self._set_status(
            current_folder=folder,
            folder_checked=0,
            folder_total=total_uids,
        )
        for idx, uid in enumerate(uids, start=1):
            raw = fetch_raw_message(conn, uid)
            if raw:
                metadata, accepted, skipped = extract_pdf_attachments(
                    raw, exclusion_patterns=exclusion_patterns
                )
                pdf_skips = [
                    skip
                    for skip in skipped
                    if skip.reason.startswith("excluded:") or skip.reason in _PDF_SKIP_REASONS
                ]
                result["skipped"] += len(pdf_skips)
                if live_totals is not None:
                    live_totals["skipped"] += len(pdf_skips)
                for skip in pdf_skips:
                    self._log(
                        f"- Skipped {sanitize_filename(skip.filename)} (UID {uid}, {skip.reason})",
                        level="warn",
                    )
                for attachment in accepted:
                    imported = self._ingest_attachment(
                        account_id, folder, uid, metadata, attachment, provider=provider
                    )
                    if imported:
                        result["imported"] += 1
                        if live_totals is not None:
                            live_totals["imported"] += 1
                        self._log(f"+ Imported {attachment.safe_filename} (UID {uid})", level="ok")
                    else:
                        result["duplicates"] += 1
                        if live_totals is not None:
                            live_totals["duplicates"] += 1
                        self._log(
                            f"= Duplicate {attachment.safe_filename} (UID {uid}, SHA-256 exists)"
                        )
                if live_totals is not None and (accepted or pdf_skips):
                    self._set_status(
                        imported=live_totals["imported"],
                        duplicates=live_totals["duplicates"],
                        skipped=live_totals["skipped"],
                        folder_checked=idx,
                    )
            if uid > last_uid:
                last_uid = uid
                self._save_folder_state(account_id, folder, uidvalidity, last_uid)
            if idx % PROGRESS_LOG_EVERY == 0:
                self._set_status(folder_checked=idx)
                self._log(
                    f"Progress {folder}: {idx}/{total_uids} messages checked (UID {uid}) · "
                    f"+{result['imported']} imported, {result['duplicates']} duplicates"
                )
        self._set_status(folder_checked=total_uids)

        if state is None or int(state["uidvalidity"]) != uidvalidity:
            self._save_folder_state(account_id, folder, uidvalidity, last_uid)

    def _save_folder_state(
        self, account_id: int, folder: str, uidvalidity: int, last_uid: int
    ) -> None:
        with index.connect(self.database) as db:
            db.execute(
                "INSERT INTO email_folder_state "
                "(account_id, folder, uidvalidity, last_uid, updated_at) "
                "VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT (account_id, folder) DO UPDATE SET "
                "uidvalidity = excluded.uidvalidity, "
                "last_uid = excluded.last_uid, "
                "updated_at = excluded.updated_at",
                (account_id, folder, uidvalidity, last_uid, int(time.time())),
            )

    def _ingest_attachment(
        self,
        account_id: int,
        folder: str,
        uid: int,
        metadata: Any,
        attachment: Any,
        *,
        provider: str = "",
    ) -> bool:
        """Persist and index one attachment. Returns False if SHA-256 already exists."""
        with index.connect(self.database) as db:
            dup = db.execute(
                "SELECT 1 FROM documents WHERE hash = ?", (attachment.sha256,)
            ).fetchone()
        if dup is not None:
            return False

        rel_dir = Path(str(account_id)) / attachment.sha256[:16]
        target_dir = self.email_pdf_dir / rel_dir
        target_dir.mkdir(parents=True, exist_ok=True)
        target = target_dir / attachment.safe_filename
        rel_path = (rel_dir / attachment.safe_filename).as_posix()

        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(dir=target_dir, prefix=".tmp-", delete=False) as tmp:
                tmp.write(attachment.data)
                tmp_path = Path(tmp.name)
            os.replace(tmp_path, target)
            tmp_path = None
            if metadata.date_ns is not None:
                ts = metadata.date_ns / 1_000_000_000
                os.utime(target, (ts, ts))
            stat = target.stat()
            pages = index.extract_pages(target)
            with index.connect(self.database) as db:
                if db.execute(
                    "SELECT 1 FROM documents WHERE hash = ?", (attachment.sha256,)
                ).fetchone():
                    target.unlink(missing_ok=True)
                    return False
                doc_id = index.store(
                    db,
                    rel_path,
                    stat.st_size,
                    stat.st_mtime_ns,
                    pages,
                    content=attachment.sha256,
                    source="email",
                )
                db.execute(
                    "INSERT OR REPLACE INTO document_email_meta "
                    "(doc_id, account_id, folder, uid, message_id, sender, subject, "
                    "email_date, original_filename, imported_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        doc_id,
                        account_id,
                        folder,
                        uid,
                        metadata.message_id,
                        metadata.sender,
                        metadata.subject,
                        metadata.date_iso,
                        attachment.filename,
                        int(time.time()),
                    ),
                )
                apply_provider_tag(db, doc_id, provider)
            index.render_thumbnail(target, self.thumbs_dir / f"{doc_id}.jpg")
        finally:
            if tmp_path is not None:
                tmp_path.unlink(missing_ok=True)

        self.scanner.bump_revision()
        return True
