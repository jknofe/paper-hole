"""Encrypted credential vault backed by SQLite and a RAM-only derived key.

The master password and derived key are never written to disk. App-specific
IMAP passwords are encrypted with AES-256-GCM using a key derived via scrypt
with a random 32-byte salt and verified against an encrypted verifier blob.
"""

import json
import os
import sqlite3
import threading
import time
from collections.abc import Callable
from hashlib import scrypt
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

DEFAULT_SCRYPT_PARAMS: dict[str, int] = {"n": 16384, "r": 8, "p": 1, "dklen": 32}
SALT_BYTES = 32
NONCE_BYTES = 12
VERIFIER_PLAINTEXT = b"paper-hole-vault-v1"
VERIFIER_AAD = b"vault-verifier"
ACCOUNT_PASSWORD_AAD = b"imap-account-password"
MIN_MASTER_PASSWORD_LENGTH = 8
MAX_AUTO_LOCK_HOURS = 8760


class VaultError(Exception):
    """Base error for credential vault operations."""


class VaultLockedError(VaultError):
    """Raised when an operation requires an unlocked vault."""


class VaultNotInitializedError(VaultError):
    """Raised when attempting to unlock or rotate before vault setup."""


class VaultAlreadyInitializedError(VaultError):
    """Raised when attempting to initialize an already-initialized vault."""


class InvalidMasterPasswordError(VaultError):
    """Raised when the supplied master password fails verifier decryption."""


def _zero_bytes(buf: bytearray | None) -> None:
    """Overwrite a mutable byte buffer in place with zeroes."""
    if buf is None:
        return
    for idx in range(len(buf)):
        buf[idx] = 0


def _derive_key(password: str, salt: bytes, params: dict[str, int]) -> bytearray:
    """Derive a symmetric key from password and salt using stdlib scrypt."""
    n = int(params["n"])
    r = int(params["r"])
    p = int(params["p"])
    dklen = int(params["dklen"])
    # Ensure sufficient maxmem headroom for scrypt (128 * n * r bytes required).
    maxmem = max(64 * 1024 * 1024, 256 * n * r)
    raw = scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=dklen, maxmem=maxmem)
    return bytearray(raw)


def _validate_auto_lock_hours(auto_lock_hours: int | None) -> None:
    if auto_lock_hours is None:
        return
    if (
        isinstance(auto_lock_hours, bool)
        or not isinstance(auto_lock_hours, int)
        or auto_lock_hours < 1
        or auto_lock_hours > MAX_AUTO_LOCK_HOURS
    ):
        raise ValueError(f"auto_lock_hours must be null or between 1 and {MAX_AUTO_LOCK_HOURS}")


def _validate_master_password(password: str) -> None:
    if not isinstance(password, str) or len(password) < MIN_MASTER_PASSWORD_LENGTH:
        raise ValueError(
            f"Master password must be at least {MIN_MASTER_PASSWORD_LENGTH} characters"
        )


def _encrypt_with_key(key: bytearray, plaintext: bytes, aad: bytes) -> tuple[bytes, bytes]:
    nonce = os.urandom(NONCE_BYTES)
    ciphertext = AESGCM(bytes(key)).encrypt(nonce, plaintext, aad)
    return nonce, ciphertext


def _decrypt_with_key(key: bytearray, nonce: bytes, ciphertext: bytes, aad: bytes) -> bytes:
    return AESGCM(bytes(key)).decrypt(nonce, ciphertext, aad)


class CredentialVault:
    """Holds the derived vault key in RAM only with optional auto-lock TTL."""

    def __init__(
        self,
        database: Path,
        *,
        kdf_params: dict[str, int] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.database = database
        self._kdf_params = dict(kdf_params or DEFAULT_SCRYPT_PARAMS)
        self._clock = clock
        self._lock = threading.RLock()
        self._key: bytearray | None = None
        self._unlocked_at: float | None = None
        self._auto_lock_hours: int | None = None

    def acquire(self) -> threading.RLock:
        """Return the vault lock so callers can serialize encryption with rotation."""
        return self._lock

    def _connect(self, *, isolation_level: str | None = "") -> sqlite3.Connection:
        db = sqlite3.connect(self.database, timeout=30, isolation_level=isolation_level)
        db.row_factory = sqlite3.Row
        return db

    def _load_meta(self, db: sqlite3.Connection) -> sqlite3.Row | None:
        return db.execute("SELECT * FROM vault_meta WHERE id = 1").fetchone()

    def _clear_key_locked(self) -> None:
        _zero_bytes(self._key)
        self._key = None
        self._unlocked_at = None

    def _check_ttl_locked(self) -> None:
        if self._key is None or self._unlocked_at is None:
            return
        if self._auto_lock_hours is None:
            return
        elapsed = self._clock() - self._unlocked_at
        if elapsed >= self._auto_lock_hours * 3600:
            self._clear_key_locked()

    def is_initialized(self) -> bool:
        db = self._connect()
        try:
            return self._load_meta(db) is not None
        finally:
            db.close()

    def is_unlocked(self) -> bool:
        with self._lock:
            self._check_ttl_locked()
            return self._key is not None

    def status(self) -> dict[str, object]:
        db = self._connect()
        try:
            meta = self._load_meta(db)
        finally:
            db.close()

        with self._lock:
            if meta is None:
                self._clear_key_locked()
                self._auto_lock_hours = None
                return {
                    "initialized": False,
                    "unlocked": False,
                    "auto_lock_hours": None,
                    "expires_in_seconds": None,
                }
            self._auto_lock_hours = meta["auto_lock_hours"]
            self._check_ttl_locked()
            unlocked = self._key is not None
            expires_in: int | None = None
            if unlocked and self._unlocked_at is not None and self._auto_lock_hours is not None:
                remaining = self._auto_lock_hours * 3600 - (self._clock() - self._unlocked_at)
                expires_in = max(0, int(remaining))
            return {
                "initialized": True,
                "unlocked": unlocked,
                "auto_lock_hours": self._auto_lock_hours,
                "expires_in_seconds": expires_in,
            }

    def initialize(
        self, master_password: str, auto_lock_hours: int | None = None
    ) -> dict[str, object]:
        _validate_master_password(master_password)
        _validate_auto_lock_hours(auto_lock_hours)
        salt = os.urandom(SALT_BYTES)
        params = dict(self._kdf_params)
        key = _derive_key(master_password, salt, params)
        v_nonce, v_ct = _encrypt_with_key(key, VERIFIER_PLAINTEXT, VERIFIER_AAD)
        now = int(time.time())
        with self._lock:
            db = self._connect(isolation_level=None)
            try:
                db.execute("BEGIN IMMEDIATE")
                if self._load_meta(db) is not None:
                    db.execute("ROLLBACK")
                    _zero_bytes(key)
                    raise VaultAlreadyInitializedError("Vault is already initialized")
                db.execute(
                    "INSERT INTO vault_meta "
                    "(id, kdf, kdf_params, salt, verifier_nonce, verifier_ct, "
                    "auto_lock_hours, created_at, updated_at) "
                    "VALUES (1, 'scrypt', ?, ?, ?, ?, ?, ?, ?)",
                    (json.dumps(params), salt, v_nonce, v_ct, auto_lock_hours, now, now),
                )
                db.execute("COMMIT")
            except Exception:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                _zero_bytes(key)
                raise
            finally:
                db.close()

            self._clear_key_locked()
            self._key = key
            self._unlocked_at = self._clock()
            self._auto_lock_hours = auto_lock_hours
        return self.status()

    def unlock(self, master_password: str) -> dict[str, object]:
        if not isinstance(master_password, str) or not master_password:
            raise InvalidMasterPasswordError("Invalid master password")
        with self._lock:
            db = self._connect()
            try:
                meta = self._load_meta(db)
            finally:
                db.close()
            if meta is None:
                raise VaultNotInitializedError("Vault is not initialized")

            params = json.loads(meta["kdf_params"])
            candidate = _derive_key(master_password, meta["salt"], params)
            try:
                plaintext = _decrypt_with_key(
                    candidate, meta["verifier_nonce"], meta["verifier_ct"], VERIFIER_AAD
                )
                if plaintext != VERIFIER_PLAINTEXT:
                    raise InvalidMasterPasswordError("Invalid master password")
            except InvalidTag:
                _zero_bytes(candidate)
                raise InvalidMasterPasswordError("Invalid master password") from None
            except Exception:
                _zero_bytes(candidate)
                raise

            self._clear_key_locked()
            self._key = candidate
            self._unlocked_at = self._clock()
            self._auto_lock_hours = meta["auto_lock_hours"]
        return self.status()

    def lock(self) -> dict[str, object]:
        with self._lock:
            self._clear_key_locked()
        return self.status()

    def reset(self) -> dict[str, object]:
        """Clear master password verifier and stored account passwords only.

        Keeps email accounts, folder sync cursors, and all imported PDFs intact.
        """
        with self._lock:
            db = self._connect(isolation_level=None)
            try:
                db.execute("BEGIN IMMEDIATE")
                db.execute("DELETE FROM vault_meta")
                db.execute(
                    "UPDATE email_accounts SET password_nonce = X'', password_ct = X'', "
                    "last_sync_status = 'password_missing', last_sync_error = NULL"
                )
                db.execute("COMMIT")
            except Exception:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise
            finally:
                db.close()
            self._clear_key_locked()
            self._auto_lock_hours = None
        return self.status()

    def set_auto_lock(self, auto_lock_hours: int | None) -> dict[str, object]:
        _validate_auto_lock_hours(auto_lock_hours)
        with self._lock:
            self._check_ttl_locked()
            if self._key is None:
                raise VaultLockedError("Vault is locked")
            db = self._connect()
            try:
                with db:
                    cur = db.execute(
                        "UPDATE vault_meta SET auto_lock_hours = ?, updated_at = ? WHERE id = 1",
                        (auto_lock_hours, int(time.time())),
                    )
                    if cur.rowcount == 0:
                        raise VaultNotInitializedError("Vault is not initialized")
            finally:
                db.close()
            self._auto_lock_hours = auto_lock_hours
            self._unlocked_at = self._clock()
        return self.status()

    def encrypt_secret(
        self, plaintext: str, aad: bytes = ACCOUNT_PASSWORD_AAD
    ) -> tuple[bytes, bytes]:
        with self._lock:
            self._check_ttl_locked()
            if self._key is None:
                raise VaultLockedError("Vault is locked")
            return _encrypt_with_key(self._key, plaintext.encode("utf-8"), aad)

    def decrypt_secret(
        self, nonce: bytes, ciphertext: bytes, aad: bytes = ACCOUNT_PASSWORD_AAD
    ) -> str:
        with self._lock:
            self._check_ttl_locked()
            if self._key is None:
                raise VaultLockedError("Vault is locked")
            return _decrypt_with_key(self._key, nonce, ciphertext, aad).decode("utf-8")

    def rotate_master_password(self, current_password: str, new_password: str) -> dict[str, object]:
        """Atomically re-encrypt verifier and all account passwords under a new key."""
        _validate_master_password(new_password)
        if not isinstance(current_password, str) or not current_password:
            raise InvalidMasterPasswordError("Invalid master password")

        with self._lock:
            old_key: bytearray | None = None
            new_key: bytearray | None = None
            db = self._connect(isolation_level=None)
            committed = False
            try:
                db.execute("BEGIN IMMEDIATE")
                meta = self._load_meta(db)
                if meta is None:
                    raise VaultNotInitializedError("Vault is not initialized")

                old_params = json.loads(meta["kdf_params"])
                old_key = _derive_key(current_password, meta["salt"], old_params)
                try:
                    verifier = _decrypt_with_key(
                        old_key, meta["verifier_nonce"], meta["verifier_ct"], VERIFIER_AAD
                    )
                except InvalidTag:
                    raise InvalidMasterPasswordError("Invalid master password") from None
                if verifier != VERIFIER_PLAINTEXT:
                    raise InvalidMasterPasswordError("Invalid master password")

                new_salt = os.urandom(SALT_BYTES)
                new_params = dict(self._kdf_params)
                new_key = _derive_key(new_password, new_salt, new_params)
                new_v_nonce, new_v_ct = _encrypt_with_key(new_key, VERIFIER_PLAINTEXT, VERIFIER_AAD)

                rows = db.execute(
                    "SELECT id, password_nonce, password_ct FROM email_accounts"
                ).fetchall()
                updates: list[tuple[bytes, bytes, int]] = []
                for row in rows:
                    if not row["password_nonce"] or not row["password_ct"]:
                        continue
                    secret = _decrypt_with_key(
                        old_key, row["password_nonce"], row["password_ct"], ACCOUNT_PASSWORD_AAD
                    )
                    n_nonce, n_ct = _encrypt_with_key(new_key, secret, ACCOUNT_PASSWORD_AAD)
                    updates.append((n_nonce, n_ct, row["id"]))

                if updates:
                    db.executemany(
                        "UPDATE email_accounts SET password_nonce = ?, password_ct = ? "
                        "WHERE id = ?",
                        updates,
                    )
                db.execute(
                    "UPDATE vault_meta SET kdf = 'scrypt', kdf_params = ?, salt = ?, "
                    "verifier_nonce = ?, verifier_ct = ?, updated_at = ? WHERE id = 1",
                    (json.dumps(new_params), new_salt, new_v_nonce, new_v_ct, int(time.time())),
                )
                db.execute("COMMIT")
                committed = True
            except Exception:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                _zero_bytes(new_key)
                raise
            finally:
                _zero_bytes(old_key)
                db.close()

            if committed and new_key is not None:
                self._clear_key_locked()
                self._key = new_key
                self._unlocked_at = self._clock()
                self._auto_lock_hours = meta["auto_lock_hours"]
        return self.status()
