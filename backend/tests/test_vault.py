"""Tests for CredentialVault lifecycle, RAM zeroing, TTL, and atomic rotation."""

import sqlite3

import pytest
from cryptography.exceptions import InvalidTag

from paper_hole.index import connect, create
from paper_hole.vault import (
    ACCOUNT_PASSWORD_AAD,
    DEFAULT_SCRYPT_PARAMS,
    CredentialVault,
    InvalidMasterPasswordError,
    VaultAlreadyInitializedError,
    VaultLockedError,
    VaultNotInitializedError,
)

TEST_KDF = {"n": 1024, "r": 8, "p": 1, "dklen": 32}


class FakeClock:
    def __init__(self, start: float = 0.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "index.sqlite"
    create(path)
    return path


def _insert_account(db_path, vault, username, password):
    nonce, ct = vault.encrypt_secret(password, aad=ACCOUNT_PASSWORD_AAD)
    with connect(db_path) as db:
        cur = db.execute(
            "INSERT INTO email_accounts "
            "(name, provider, host, port, username, password_nonce, password_ct, "
            "lookback_years, enabled, backfill_done, created_at) "
            "VALUES (?, 'gmail', 'imap.gmail.com', 993, ?, ?, ?, 2, 1, 0, 1)",
            (username, username, nonce, ct),
        )
        return int(cur.lastrowid)


def test_default_scrypt_params_are_pi_friendly():
    assert DEFAULT_SCRYPT_PARAMS == {"n": 16384, "r": 8, "p": 1, "dklen": 32}


def test_vault_lifecycle_ram_zeroing_and_secret_protection(db_path):
    vault = CredentialVault(db_path, kdf_params=TEST_KDF)
    assert vault.status() == {
        "initialized": False,
        "unlocked": False,
        "auto_lock_hours": None,
        "expires_in_seconds": None,
    }

    with pytest.raises(VaultNotInitializedError):
        vault.unlock("master-pass-123")
    with pytest.raises(ValueError):
        vault.initialize("short")

    master = "correct-horse-battery-staple"
    app_secret = "abcd-efgh-ijkl-mnop"
    status = vault.initialize(master)
    assert status["initialized"] is True and status["unlocked"] is True

    with pytest.raises(VaultAlreadyInitializedError):
        vault.initialize("another-strong-pass")

    key_ref = vault._key
    assert key_ref is not None and any(b != 0 for b in key_ref)

    n1, c1 = vault.encrypt_secret(app_secret)
    n2, c2 = vault.encrypt_secret(app_secret)
    assert n1 != n2 and c1 != c2
    assert vault.decrypt_secret(n1, c1) == app_secret
    with pytest.raises(InvalidTag):
        vault.decrypt_secret(n1, c1, aad=b"wrong-aad")

    # Lock clears and zeroes the in-memory key buffer in place.
    locked = vault.lock()
    assert locked["unlocked"] is False
    assert vault._key is None
    assert all(b == 0 for b in key_ref)

    with pytest.raises(VaultLockedError):
        vault.encrypt_secret("secret")
    with pytest.raises(VaultLockedError):
        vault.decrypt_secret(n1, c1)

    # Wrong password rejected; correct password restores decryption.
    with pytest.raises(InvalidMasterPasswordError):
        vault.unlock("wrong-password")
    assert vault.is_unlocked() is False
    vault.unlock(master)
    assert vault.decrypt_secret(n1, c1) == app_secret

    # Neither master password nor app secret is stored in plaintext on disk.
    raw = db_path.read_bytes()
    assert master.encode("utf-8") not in raw
    assert app_secret.encode("utf-8") not in raw


def test_vault_auto_lock_ttl(db_path):
    clock = FakeClock(1000.0)
    vault = CredentialVault(db_path, kdf_params=TEST_KDF, clock=clock)
    vault.initialize("strong-master-pw")

    # Default: stays unlocked indefinitely until restart or manual lock.
    clock.advance(10 * 365 * 86400)
    assert vault.is_unlocked() is True

    with pytest.raises(ValueError):
        vault.set_auto_lock(0)
    with pytest.raises(ValueError):
        vault.set_auto_lock(True)  # type: ignore[arg-type]

    cfg = vault.set_auto_lock(72)
    assert cfg["auto_lock_hours"] == 72
    assert cfg["expires_in_seconds"] == 72 * 3600

    key_ref = vault._key
    assert key_ref is not None

    clock.advance(72 * 3600 - 1)
    assert vault.is_unlocked() is True
    assert vault.status()["expires_in_seconds"] == 1

    clock.advance(1)
    assert vault.is_unlocked() is False
    assert all(b == 0 for b in key_ref)
    with pytest.raises(VaultLockedError):
        vault.encrypt_secret("nope")


def test_atomic_master_password_rotation_and_rollback(db_path, monkeypatch):
    old_pw = "old-master-password-1"
    new_pw = "new-master-password-2"
    vault = CredentialVault(db_path, kdf_params=TEST_KDF)
    vault.initialize(old_pw)

    id1 = _insert_account(db_path, vault, "one@example.test", "secret-one")
    id2 = _insert_account(db_path, vault, "two@example.test", "secret-two")

    # Wrong current password leaves vault and DB untouched.
    with pytest.raises(InvalidMasterPasswordError):
        vault.rotate_master_password("incorrect-current", new_pw)
    # Weak new password rejected.
    with pytest.raises(ValueError):
        vault.rotate_master_password(old_pw, "tiny")

    # Corrupt second row so decryption fails mid-rotation -> transaction rolls back cleanly.
    with connect(db_path) as db:
        orig_row = db.execute(
            "SELECT password_nonce, password_ct FROM email_accounts WHERE id = ?", (id2,)
        ).fetchone()
        db.execute(
            "UPDATE email_accounts SET password_ct = ? WHERE id = ?",
            (bytes([orig_row["password_ct"][0] ^ 0xFF]) + orig_row["password_ct"][1:], id2),
        )
    with pytest.raises(InvalidTag):
        vault.rotate_master_password(old_pw, new_pw)

    # Restore valid row and verify old password still works.
    with connect(db_path) as db:
        db.execute(
            "UPDATE email_accounts SET password_ct = ? WHERE id = ?",
            (orig_row["password_ct"], id2),
        )
    vault.lock()
    vault.unlock(old_pw)

    # Successful atomic rotation re-encrypts both accounts and verifier blob.
    old_key_ref = vault._key
    vault.rotate_master_password(old_pw, new_pw)
    assert all(b == 0 for b in old_key_ref)

    vault.lock()
    with pytest.raises(InvalidMasterPasswordError):
        vault.unlock(old_pw)
    vault.unlock(new_pw)

    with sqlite3.connect(db_path) as db:
        db.row_factory = sqlite3.Row
        rows = {row["id"]: row for row in db.execute("SELECT * FROM email_accounts ORDER BY id")}
    assert vault.decrypt_secret(rows[id1]["password_nonce"], rows[id1]["password_ct"]) == (
        "secret-one"
    )
    assert vault.decrypt_secret(rows[id2]["password_nonce"], rows[id2]["password_ct"]) == (
        "secret-two"
    )


def test_vault_reset_clears_only_passwords_and_rotation_skips_empty_accounts(db_path):
    vault = CredentialVault(db_path, kdf_params=TEST_KDF)
    vault.initialize("initial-master-pw")
    id1 = _insert_account(db_path, vault, "one@example.test", "secret-one")
    id2 = _insert_account(db_path, vault, "two@example.test", "secret-two")
    key_ref = vault._key
    assert key_ref is not None

    reset_status = vault.reset()
    assert reset_status["initialized"] is False and reset_status["unlocked"] is False
    assert all(b == 0 for b in key_ref)

    with sqlite3.connect(db_path) as db:
        db.row_factory = sqlite3.Row
        assert db.execute("SELECT COUNT(*) FROM vault_meta").fetchone()[0] == 0
        rows = {row["id"]: row for row in db.execute("SELECT * FROM email_accounts ORDER BY id")}
    assert set(rows) == {id1, id2}
    for row in rows.values():
        assert row["password_nonce"] == b""
        assert row["password_ct"] == b""
        assert row["last_sync_status"] == "password_missing"
        assert row["host"] == "imap.gmail.com"
        assert row["lookback_years"] == 2

    # Re-initialize, restore password on account 1 only, then rotate master password.
    vault.initialize("new-master-pw-1")
    n1, c1 = vault.encrypt_secret("reentered-secret")
    with connect(db_path) as db:
        db.execute(
            "UPDATE email_accounts SET password_nonce = ?, password_ct = ?, "
            "last_sync_status = NULL WHERE id = ?",
            (n1, c1, id1),
        )
    vault.rotate_master_password("new-master-pw-1", "rotated-master-pw-2")
    vault.lock()
    vault.unlock("rotated-master-pw-2")
    with sqlite3.connect(db_path) as db:
        db.row_factory = sqlite3.Row
        r1 = db.execute("SELECT * FROM email_accounts WHERE id = ?", (id1,)).fetchone()
        r2 = db.execute("SELECT * FROM email_accounts WHERE id = ?", (id2,)).fetchone()
    assert vault.decrypt_secret(r1["password_nonce"], r1["password_ct"]) == "reentered-secret"
    assert r2["password_nonce"] == b"" and r2["password_ct"] == b""
