"""Tests for IMAP folder resolution, sync lifecycle, UIDVALIDITY fallback, dedupe, and API."""

import io
import logging
import ssl
import zipfile
from datetime import date
from email.message import EmailMessage

import pytest
from fastapi.testclient import TestClient

from paper_hole import index
from paper_hole.api import create_app
from paper_hole.email_sync import EmailSyncService
from paper_hole.imap_client import parse_list_line, resolve_folders
from paper_hole.search import search
from paper_hole.vault import CredentialVault, VaultLockedError

TEST_KDF = {"n": 1024, "r": 8, "p": 1, "dklen": 32}


def _make_msg(
    filename: str,
    pdf_bytes: bytes,
    *,
    subject: str = "Rechnung Nr. 42",
    sender: str = "shop@example.test",
    message_id: str = "<m1@example.test>",
    maintype: str = "application",
    subtype: str = "octet-stream",
) -> bytes:
    msg = EmailMessage()
    msg["From"] = sender
    msg["Subject"] = subject
    msg["Date"] = "Wed, 20 May 2026 09:00:00 +0000"
    msg["Message-ID"] = message_id
    msg.set_content("Attached document.")
    msg.add_attachment(pdf_bytes, maintype=maintype, subtype=subtype, filename=filename)
    return msg.as_bytes()


class FakeImap:
    """In-memory IMAP4_SSL double verifying TLS, readonly=True, and BODY.PEEK[]."""

    def __init__(self, mailboxes: dict[str, tuple[int, dict[int, bytes]]], list_lines: list[bytes]):
        self.mailboxes = mailboxes
        self.list_lines = list_lines
        self.selected_readonly: list[tuple[str, bool]] = []
        self.search_calls: list[tuple] = []
        self.fetch_calls: list[tuple] = []
        self.current_folder: str | None = None
        self.logged_out = False
        self.ssl_context: ssl.SSLContext | None = None
        self.host = ""
        self.port = 0

    def connect(self, host, port, ssl_context=None, timeout=None):
        self.host = host
        self.port = port
        self.ssl_context = ssl_context
        return self

    def login(self, username, password):
        self.username = username
        self.password = password
        return "OK", [b"logged in"]

    def list(self):
        return "OK", list(self.list_lines)

    def select(self, mailbox, readonly=False):
        clean = mailbox.strip('"').replace('\\"', '"').replace("\\\\", "\\")
        self.selected_readonly.append((clean, readonly))
        if clean not in self.mailboxes:
            return "NO", [b"missing"]
        self.current_folder = clean
        return "OK", [str(len(self.mailboxes[clean][1])).encode()]

    def response(self, code):
        if code == "UIDVALIDITY" and self.current_folder is not None:
            uv, _ = self.mailboxes[self.current_folder]
            return code, [str(uv).encode()]
        return code, [None]

    def status(self, mailbox, names):
        clean = mailbox.strip('"').replace('\\"', '"').replace("\\\\", "\\")
        uv, _ = self.mailboxes[clean]
        return "OK", [f'"{clean}" (UIDVALIDITY {uv})'.encode()]

    def uid(self, command, *args):
        if command == "SEARCH":
            self.search_calls.append(args)
            _, msgs = self.mailboxes[self.current_folder]
            all_uids = sorted(msgs)
            if "UID" in args:
                rng = args[args.index("UID") + 1]
                start = int(rng.split(":")[0])
                hits = [u for u in all_uids if u >= start]
                # Emulate RFC 3501 quirk: returning highest UID when range exceeds max.
                if not hits and all_uids:
                    hits = [all_uids[-1]]
                return "OK", [" ".join(str(u) for u in hits).encode()]
            return "OK", [" ".join(str(u) for u in all_uids).encode()]
        if command == "FETCH":
            uid_val = int(args[0])
            spec = args[1]
            self.fetch_calls.append((uid_val, spec))
            _, msgs = self.mailboxes[self.current_folder]
            if uid_val not in msgs:
                return "NO", [None]
            return "OK", [(b"1 (BODY[] {10})", msgs[uid_val])]
        return "NO", [None]

    def logout(self):
        self.logged_out = True
        return "BYE", [b"bye"]


@pytest.fixture
def poppler(monkeypatch):
    def extract(pdf):
        content = pdf.read_bytes()
        if b"broken" in content:
            return None
        return [content.decode("utf-8", errors="ignore")]

    monkeypatch.setattr(index, "extract_pages", extract)
    monkeypatch.setattr(index, "render_thumbnail", lambda pdf, target: target.write_bytes(b"img"))


def test_provider_folder_resolution():
    gmail_listed = [
        parse_list_line(b'(\\HasNoChildren) "/" "INBOX"'),
        parse_list_line(b'(\\HasNoChildren \\All) "/" "[Gmail]/All Mail"'),
        parse_list_line(b'(\\HasNoChildren \\Sent) "/" "[Gmail]/Sent Mail"'),
    ]
    assert resolve_folders(gmail_listed, "gmail") == ["[Gmail]/All Mail"]

    gmail_de = [
        parse_list_line(b'(\\HasNoChildren) "/" "INBOX"'),
        parse_list_line(b'(\\HasNoChildren \\All) "/" "[Google Mail]/Alle Nachrichten"'),
    ]
    assert resolve_folders(gmail_de, "gmail") == ["[Google Mail]/Alle Nachrichten"]

    icloud_listed = [
        parse_list_line(b'(\\HasNoChildren) "/" "Notes"'),
        parse_list_line(b'(\\HasNoChildren \\Junk) "/" "Junk"'),
        parse_list_line(b'(\\HasNoChildren) "/" "Deleted Messages"'),
        parse_list_line(b'(\\HasNoChildren \\Trash) "/" "Trash"'),
        parse_list_line(b'(\\HasNoChildren) "/" "Trash/Old"'),
        parse_list_line(b'(\\HasNoChildren \\Drafts) "/" "Drafts"'),
        parse_list_line(b'(\\HasNoChildren) "/" "Invoices"'),
        parse_list_line(b'(\\HasNoChildren) "/" "Sent Messages"'),
        parse_list_line(b'(\\HasNoChildren) "/" "Archive"'),
        parse_list_line(b'(\\HasNoChildren) "/" "INBOX"'),
        parse_list_line(b'(\\Noselect) "/" "Virtual"'),
    ]
    assert resolve_folders(icloud_listed, "icloud") == [
        "INBOX",
        "Archive",
        "Sent Messages",
        "Invoices",
    ]
    assert resolve_folders(icloud_listed, "custom", ["Tax", "Receipts"]) == ["Tax", "Receipts"]


def test_sync_lifecycle_security_uidvalidity_and_deduplication(tmp_path, poppler, caplog):
    caplog.set_level(logging.DEBUG)
    pdf_root = tmp_path / "pdfs"
    pdf_root.mkdir()
    existing_pdf = b"%PDF-1.4\nExisting Folder Document"
    (pdf_root / "existing.pdf").write_bytes(existing_pdf)

    invoice_pdf = b"%PDF-1.4\nRechnungsnummer 99 Gesamtbetrag 49 EUR"
    second_pdf = b"%PDF-1.4\nSteuerbescheid Einkommensteuer 2026"
    duplicate_pdf = b"%PDF-1.4\nKontoauszug Sparkasse 2026"
    icloud_pdf = b"%PDF-1.4\nVersicherungsschein Police Nr 42"
    agb_pdf = b"%PDF-1.4\nAllgemeine Geschaeftsbedingungen"

    gmail_mailboxes = {
        "[Gmail]/All Mail": (
            100,
            {
                1: _make_msg("already-in-folder.pdf", existing_pdf, message_id="<dup1@test>"),
                2: _make_msg("Rechnung_99.pdf", invoice_pdf, message_id="<inv1@test>"),
                3: _make_msg("AGB_2026.pdf", agb_pdf, message_id="<agb1@test>"),
                4: _make_msg("Kontoauszug.pdf", duplicate_pdf, message_id="<bank1@test>"),
            },
        )
    }
    icloud_mailboxes = {
        "INBOX": (
            50,
            {
                10: _make_msg("Kontoauszug_copy.pdf", duplicate_pdf, message_id="<bank2@test>"),
                11: _make_msg("Police_42.pdf", icloud_pdf, message_id="<ins1@test>"),
            },
        ),
        "Archive": (51, {}),
        "Sent Messages": (52, {}),
        "Trash": (53, {99: _make_msg("Trash.pdf", second_pdf, message_id="<trash@test>")}),
    }

    gmail_fakes: list[FakeImap] = []
    icloud_fakes: list[FakeImap] = []

    def factory(host, port, ssl_context=None, timeout=None):
        if host == "imap.gmail.com":
            fake = FakeImap(
                gmail_mailboxes,
                [b'(\\HasNoChildren \\All) "/" "[Gmail]/All Mail"'],
            )
            gmail_fakes.append(fake)
        else:
            fake = FakeImap(
                icloud_mailboxes,
                [
                    b'(\\HasNoChildren) "/" "INBOX"',
                    b'(\\HasNoChildren) "/" "Archive"',
                    b'(\\HasNoChildren) "/" "Sent Messages"',
                    b'(\\HasNoChildren \\Trash) "/" "Trash"',
                ],
            )
            icloud_fakes.append(fake)
        return fake.connect(host, port, ssl_context=ssl_context, timeout=timeout)

    data_dir = tmp_path / "data"
    scanner = index.Scanner(pdf_root, data_dir)
    scanner.start()
    scanner.wait()

    vault = CredentialVault(scanner.database, kdf_params=TEST_KDF)
    secret_master = "super-secret-master-pw"
    secret_gmail = "gmail-app-password-xyz"
    secret_icloud = "icloud-app-password-abc"
    vault.initialize(secret_master)

    service = EmailSyncService(
        scanner.database,
        data_dir / "email_pdfs",
        scanner.thumbs,
        scanner,
        vault,
        imap_factory=factory,
    )

    acc_gmail = service.add_account(
        name="Gmail",
        provider="gmail",
        username="user1@example.test",
        password=secret_gmail,
        lookback_years=3,
        trigger_backfill=False,
    )
    acc_icloud = service.add_account(
        name="iCloud",
        provider="icloud",
        username="user2@example.test",
        password=secret_icloud,
        lookback_years=2,
        trigger_backfill=False,
    )

    # First sync: imports invoice_pdf, duplicate_pdf, icloud_pdf; skips existing_pdf & AGB.
    res1 = service.sync_all(trigger="manual")
    assert res1["status"] == "ok"
    assert res1["imported"] == 3
    assert res1["duplicates"] == 2  # existing_pdf in folder + duplicate_pdf in iCloud
    assert res1["skipped"] == 1
    assert res1["uidvalidity_resets"] == 0

    # Security guardrails verified on fakes.
    for fake in gmail_fakes + icloud_fakes:
        assert fake.ssl_context is not None
        assert fake.ssl_context.verify_mode == ssl.CERT_REQUIRED
        assert fake.ssl_context.check_hostname is True
        assert all(ro is True for _, ro in fake.selected_readonly)
        assert all(spec == "(BODY.PEEK[])" for _, spec in fake.fetch_calls)
        assert fake.logged_out is True

    # Trash folder was never selected on iCloud.
    assert "Trash" not in [name for name, _ in icloud_fakes[0].selected_readonly]
    # Lookback SINCE used on initial backfill.
    assert "SINCE" in gmail_fakes[0].search_calls[0]

    # Email metadata preserved and auto-tags applied.
    with index.connect(scanner.database) as db:
        meta_rows = {
            row["original_filename"]: row for row in db.execute("SELECT * FROM document_email_meta")
        }
        assert set(meta_rows) == {"Rechnung_99.pdf", "Kontoauszug.pdf", "Police_42.pdf"}
        assert meta_rows["Rechnung_99.pdf"]["sender"] == "shop@example.test"
        assert meta_rows["Rechnung_99.pdf"]["subject"] == "Rechnung Nr. 42"
        assert meta_rows["Rechnung_99.pdf"]["account_id"] == acc_gmail["id"]
        assert meta_rows["Rechnung_99.pdf"]["folder"] == "[Gmail]/All Mail"
        inv_tags = {
            r["tag"]
            for r in db.execute(
                "SELECT tag FROM document_tags WHERE doc_id = ?",
                (meta_rows["Rechnung_99.pdf"]["doc_id"],),
            )
        }
        assert {"rechnung", "google-mail"} <= inv_tags
        ins_tags = {
            r["tag"]
            for r in db.execute(
                "SELECT tag FROM document_tags WHERE doc_id = ?",
                (meta_rows["Police_42.pdf"]["doc_id"],),
            )
        }
        assert {"versicherung", "icloud-mail"} <= ins_tags

        assert {r["name"] for r in search(db, "/google-mail")["results"]} == {
            "Rechnung_99.pdf",
            "Kontoauszug.pdf",
        }
        assert {r["name"] for r in search(db, "/gmail")["results"]} == {
            "Rechnung_99.pdf",
            "Kontoauszug.pdf",
        }
        assert [r["name"] for r in search(db, "/icloud-mail")["results"]] == ["Police_42.pdf"]
        assert [r["name"] for r in search(db, "/icloud")["results"]] == ["Police_42.pdf"]
        assert [r["name"] for r in search(db, "/apple-mail")["results"]] == ["Police_42.pdf"]

    # Folder rescan must not remove email-imported documents.
    scanner.start()
    scanner.wait()
    with index.connect(scanner.database) as db:
        sources = {row["source"] for row in db.execute("SELECT source FROM documents")}
        assert sources == {"folder", "email"}

    # Incremental sync with no new UIDs imports nothing and handles RFC 3501 quirk.
    gmail_fakes.clear()
    res2 = service.sync_account(acc_gmail["id"], trigger="manual")
    assert res2["imported"] == 0 and res2["duplicates"] == 0
    assert gmail_fakes[0].search_calls[0] == (None, "UID", "5:*")
    assert gmail_fakes[0].fetch_calls == []
    # Cumulative total_imported_count stays 2 even when last_imported_count becomes 0.
    gmail_after_noop = service.get_account(acc_gmail["id"])
    assert gmail_after_noop["total_imported_count"] == 2
    assert gmail_after_noop["last_imported_count"] == 0

    # Add new message UID 5 -> fetched incrementally and capture mid-sync progress fields.
    gmail_mailboxes["[Gmail]/All Mail"][1][5] = _make_msg(
        "Steuer_2026.pdf", second_pdf, message_id="<tax1@test>"
    )
    seen_progress = []
    real_ingest = service._ingest_attachment

    def tracking_ingest(*args, **kwargs):
        seen_progress.append(service.status())
        return real_ingest(*args, **kwargs)

    service._ingest_attachment = tracking_ingest
    try:
        res3 = service.sync_account(acc_gmail["id"], trigger="manual")
    finally:
        service._ingest_attachment = real_ingest
    assert res3["imported"] == 1
    assert seen_progress
    assert seen_progress[0]["current_account_id"] == acc_gmail["id"]
    assert seen_progress[0]["current_folder"] == "[Gmail]/All Mail"
    assert seen_progress[0]["folder_total"] == 1
    done_status = service.status()
    assert done_status["current_account_id"] is None
    assert done_status["current_folder"] is None
    assert done_status["folder_checked"] == 0
    assert done_status["folder_total"] == 0
    gmail_after_uid5 = service.get_account(acc_gmail["id"])
    assert gmail_after_uid5["total_imported_count"] == 3
    assert gmail_after_uid5["last_imported_count"] == 1

    # UIDVALIDITY change triggers lookback fallback without duplicating existing docs.
    gmail_mailboxes["[Gmail]/All Mail"] = (
        200,
        dict(gmail_mailboxes["[Gmail]/All Mail"][1]),
    )
    gmail_fakes.clear()
    res4 = service.sync_account(acc_gmail["id"], trigger="manual")
    assert res4["uidvalidity_resets"] == 1
    assert res4["imported"] == 0
    assert res4["duplicates"] == 4
    assert "SINCE" in gmail_fakes[0].search_calls[0]

    # Removing a document lowers total_imported_count accurately.
    with index.connect(scanner.database) as db:
        removed_doc = db.execute(
            "SELECT doc_id FROM document_email_meta WHERE account_id = ? LIMIT 1",
            (acc_gmail["id"],),
        ).fetchone()["doc_id"]
        index.remove(db, removed_doc)
    assert service.get_account(acc_gmail["id"])["total_imported_count"] == 2

    # When vault is locked, scheduled sync skips cleanly with vault_locked status.
    vault.lock()
    res_locked = service.sync_all(trigger="scheduled")
    assert res_locked["status"] == "vault_locked"
    assert service.get_account(acc_icloud["id"])["last_sync_status"] == "vault_locked"

    # Secrets must never appear in logs.
    log_text = caplog.text
    assert secret_master not in log_text
    assert secret_gmail not in log_text
    assert secret_icloud not in log_text
    assert "LOGIN" not in log_text


def test_email_api_endpoints_write_only_and_serving(tmp_path, poppler, monkeypatch):
    pdf_root = tmp_path / "pdfs"
    pdf_root.mkdir()
    data_dir = tmp_path / "data"
    invoice_pdf = b"%PDF-1.4\nRechnungsnummer 777 Gesamtbetrag 12 EUR"

    def factory(host, port, ssl_context=None, timeout=None):
        fake = FakeImap(
            {
                "[Gmail]/All Mail": (
                    1,
                    {1: _make_msg("Bill_777.pdf", invoice_pdf, message_id="<b777@test>")},
                )
            },
            [b'(\\HasNoChildren \\All) "/" "[Gmail]/All Mail"'],
        )
        return fake.connect(host, port, ssl_context=ssl_context, timeout=timeout)

    monkeypatch.setattr("paper_hole.email_sync.imaplib.IMAP4_SSL", factory)

    with TestClient(create_app(pdf_root, data_dir)) as client:
        client.app.state.scanner.wait()
        client.app.state.vault._kdf_params = TEST_KDF
        client.app.state.email_sync._imap_factory = factory

        # Uninitialized vault rejects account creation & sync.
        assert client.get("/api/email/vault").json()["initialized"] is False
        assert client.post("/api/email/sync").status_code == 423

        setup = client.post(
            "/api/email/vault/setup",
            json={"master_password": "api-master-password", "auto_lock_hours": 72},
        )
        assert setup.status_code == 201
        assert setup.headers["cache-control"] == "no-store"
        assert setup.json()["unlocked"] is True

        # Test connection endpoint works and returns folder count.
        test_res = client.post(
            "/api/email/accounts/test",
            json={
                "provider": "gmail",
                "username": "u@example.test",
                "password": "app-pw-value",
            },
        )
        assert test_res.status_code == 200
        assert test_res.json()["ok"] is True

        # Create account triggers initial backfill; password is never echoed back.
        created = client.post(
            "/api/email/accounts",
            json={
                "name": "Personal Gmail",
                "provider": "gmail",
                "username": "u@example.test",
                "password": "app-pw-value",
                "lookback_years": 2,
                "trigger_backfill": True,
            },
        )
        assert created.status_code == 201
        body = created.json()
        assert "password" not in body and "password_ct" not in body and "password_nonce" not in body
        client.app.state.email_sync.wait(timeout=5)

        listed_accounts = client.get("/api/email/accounts")
        assert listed_accounts.status_code == 200
        assert "app-pw-value" not in listed_accounts.text

        # Imported email PDF is served by /file and bundled via /api/bundle.
        docs = client.get("/api/documents").json()["results"]
        assert [d["name"] for d in docs] == ["Bill_777.pdf"]
        doc_id = docs[0]["id"]
        assert client.get(f"/api/documents/{doc_id}/file").content == invoice_pdf
        bundle_res = client.post("/api/bundle", json={"ids": [doc_id]})
        assert bundle_res.status_code == 200
        with zipfile.ZipFile(io.BytesIO(bundle_res.content)) as zf:
            assert zf.read("Bill_777.pdf") == invoice_pdf

        # Settings update round-trips.
        settings_res = client.put(
            "/api/email/settings",
            json={"exclusion_patterns": ["AGB", " CustomPattern "]},
        )
        assert settings_res.status_code == 200
        assert settings_res.json()["exclusion_patterns"] == ["AGB", "CustomPattern"]

        # Lock -> manual sync and account update return 423 vault_locked.
        assert client.post("/api/email/vault/lock").json()["unlocked"] is False
        assert client.post("/api/email/sync").status_code == 423
        assert (
            client.put(
                f"/api/email/accounts/{body['id']}",
                json={"host": "attacker.example.test"},
            ).status_code
            == 423
        )

        # Unlock, update config & account (provider switch updates preset host), test saved account.
        assert (
            client.post("/api/email/vault/unlock", json={"master_password": "wrong"}).status_code
            == 401
        )
        assert (
            client.post(
                "/api/email/vault/unlock", json={"master_password": "api-master-password"}
            ).status_code
            == 200
        )
        cfg_res = client.put("/api/email/vault/config", json={"auto_lock_hours": 24})
        assert cfg_res.status_code == 200 and cfg_res.json()["auto_lock_hours"] == 24

        upd_res = client.put(
            f"/api/email/accounts/{body['id']}",
            json={"name": "iCloud Mail", "provider": "icloud"},
        )
        assert upd_res.status_code == 200
        assert upd_res.json()["host"] == "imap.mail.me.com"
        assert upd_res.json()["port"] == 993

        saved_test = client.post(f"/api/email/accounts/{body['id']}/test")
        assert saved_test.status_code == 200 and saved_test.json()["ok"] is True

        # Path confinement: symlink replacing an email-imported PDF outside email_root -> 404.
        secret = tmp_path / "secret.pdf"
        secret.write_bytes(b"%PDF-1.4 secret")
        with index.connect(client.app.state.scanner.database) as db:
            row = db.execute("SELECT path FROM documents WHERE id = ?", (doc_id,)).fetchone()
        email_file = data_dir / "email_pdfs" / row["path"]
        email_file.unlink()
        email_file.symlink_to(secret)
        assert client.get(f"/api/documents/{doc_id}/file").status_code == 404

        assert (
            client.post(
                "/api/email/vault/rotate",
                json={
                    "current_password": "api-master-password",
                    "new_password": "api-master-password-new",
                },
            ).status_code
            == 200
        )
        assert client.delete(f"/api/email/accounts/{body['id']}").status_code == 200
        assert client.get("/api/email/accounts").json()["accounts"] == []


def test_empty_lookback_folder_keeps_since_search(tmp_path, poppler):
    mailboxes = {"[Gmail]/All Mail": (77, {})}
    fakes: list[FakeImap] = []

    def factory(host, port, ssl_context=None, timeout=None):
        fake = FakeImap(mailboxes, [b'(\\HasNoChildren \\All) "/" "[Gmail]/All Mail"'])
        fakes.append(fake)
        return fake.connect(host, port, ssl_context=ssl_context, timeout=timeout)

    pdf_root = tmp_path / "pdfs"
    pdf_root.mkdir()
    data_dir = tmp_path / "data"
    scanner = index.Scanner(pdf_root, data_dir)
    vault = CredentialVault(scanner.database, kdf_params=TEST_KDF)
    vault.initialize("strong-master-pw")
    service = EmailSyncService(
        scanner.database,
        data_dir / "email_pdfs",
        scanner.thumbs,
        scanner,
        vault,
        imap_factory=factory,
    )
    acc = service.add_account(
        name="Empty Gmail",
        provider="gmail",
        username="empty@example.test",
        password="pw",
        lookback_years=1,
        trigger_backfill=False,
    )
    assert service.sync_account(acc["id"])["imported"] == 0
    assert "SINCE" in fakes[0].search_calls[0]

    # Second sync still uses SINCE because last_uid remained 0.
    fakes.clear()
    assert service.sync_account(acc["id"])["imported"] == 0
    assert "SINCE" in fakes[0].search_calls[0]


def test_single_account_sync_while_locked_only_marks_that_account(tmp_path, poppler):
    pdf_root = tmp_path / "pdfs"
    pdf_root.mkdir()
    data_dir = tmp_path / "data"
    scanner = index.Scanner(pdf_root, data_dir)
    vault = CredentialVault(scanner.database, kdf_params=TEST_KDF)
    vault.initialize("strong-master-pw")
    service = EmailSyncService(
        scanner.database,
        data_dir / "email_pdfs",
        scanner.thumbs,
        scanner,
        vault,
    )
    acc1 = service.add_account(
        name="One",
        provider="gmail",
        username="one@example.test",
        password="pw1",
        trigger_backfill=False,
    )
    acc2 = service.add_account(
        name="Two",
        provider="icloud",
        username="two@example.test",
        password="pw2",
        trigger_backfill=False,
    )
    vault.lock()
    with pytest.raises(VaultLockedError):
        service.start_sync(account_id=acc1["id"], trigger="manual")
    assert service.get_account(acc1["id"])["last_sync_status"] == "vault_locked"
    assert service.get_account(acc2["id"])["last_sync_status"] is None


def test_imap_date_format_is_locale_independent():
    from paper_hole.imap_client import format_imap_date

    assert format_imap_date(date(2026, 3, 5)) == "05-Mar-2026"
    assert format_imap_date(date(2026, 12, 31)) == "31-Dec-2026"


def test_sync_logs_stream_cursor_clear_and_no_secrets(tmp_path, poppler):
    pdf_root = tmp_path / "pdfs"
    pdf_root.mkdir()
    data_dir = tmp_path / "data"
    invoice_pdf = b"%PDF-1.4\nRechnungsnummer 404 Gesamtbetrag 20 EUR"
    agb_pdf = b"%PDF-1.4\nAGB text"

    img_msg = EmailMessage()
    img_msg["From"] = "news@example.test"
    img_msg["Subject"] = "Inline image test"
    img_msg["Message-ID"] = "<img@test>"
    img_msg.set_content("body")
    img_msg.add_attachment(
        b"\x89PNG\r\n\x1a\n", maintype="image", subtype="png", filename="logo.png"
    )
    img_msg.add_attachment(invoice_pdf, maintype="application", subtype="pdf", filename="Bill.pdf")

    mailboxes = {
        "[Gmail]/All Mail": (
            7,
            {
                1: img_msg.as_bytes(),
                2: _make_msg("AGB_2026.pdf", agb_pdf, message_id="<agb@test>"),
                3: _make_msg("Bill_dup.pdf", invoice_pdf, message_id="<dup@test>"),
            },
        )
    }

    def factory(host, port, ssl_context=None, timeout=None):
        fake = FakeImap(mailboxes, [b'(\\HasNoChildren \\All) "/" "[Gmail]/All Mail"'])
        return fake.connect(host, port, ssl_context=ssl_context, timeout=timeout)

    master_pw = "log-test-master-secret"
    app_pw = "log-test-app-secret-999"

    with TestClient(create_app(pdf_root, data_dir)) as client:
        client.app.state.scanner.wait()
        client.app.state.vault._kdf_params = TEST_KDF
        client.app.state.email_sync._imap_factory = factory

        client.post("/api/email/vault/setup", json={"master_password": master_pw})
        client.post(
            "/api/email/accounts",
            json={
                "name": "LogGmail",
                "provider": "gmail",
                "username": "log@example.test",
                "password": app_pw,
                "lookback_years": 2,
                "trigger_backfill": True,
            },
        )
        client.app.state.email_sync.wait(timeout=5)

        logs_res = client.get("/api/email/logs")
        assert logs_res.status_code == 200
        assert logs_res.headers["cache-control"] == "no-store"
        payload = logs_res.json()
        messages = [entry["message"] for entry in payload["entries"]]
        joined = "\n".join(messages)

        assert "Sync started (backfill)" in joined
        assert "+ Imported Bill.pdf (UID 1)" in joined
        assert "- Skipped AGB_2026.pdf (UID 2" in joined
        assert "= Duplicate Bill_dup.pdf (UID 3" in joined
        assert "Sync finished (ok):" in joined
        # Inline images must not spam the live log or inflate skipped PDF count.
        assert "logo.png" not in joined
        assert client.get("/api/email/sync").json()["skipped"] == 1
        assert "1 skipped" in joined
        # Secrets must never appear in logs.
        assert master_pw not in joined
        assert app_pw not in joined
        assert "LOGIN" not in joined

        # Cursor returns only newer entries.
        cursor = payload["next_seq"]
        assert client.get(f"/api/email/logs?after={cursor}").json()["entries"] == []

        # Clear empties buffer while preserving monotonic next_seq.
        cleared = client.delete("/api/email/logs")
        assert cleared.status_code == 200
        assert cleared.json()["next_seq"] == cursor
        after_clear = client.get("/api/email/logs").json()
        assert after_clear["entries"] == []
        assert after_clear["next_seq"] == cursor
        assert after_clear["oldest_seq"] == cursor + 1

        # Trigger a failed login/test connection and verify no secrets leak into logs.
        def failing_factory(host, port, ssl_context=None, timeout=None):
            class FailingImap(FakeImap):
                def login(self, username, password):
                    raise RuntimeError(f"bad auth {password}")

            return FailingImap({}, []).connect(host, port, ssl_context=ssl_context, timeout=timeout)

        client.app.state.email_sync._imap_factory = failing_factory
        client.post(
            "/api/email/accounts/test",
            json={
                "provider": "gmail",
                "username": "log@example.test",
                "password": app_pw,
            },
        )
        fail_logs = "\n".join(
            entry["message"]
            for entry in client.get(f"/api/email/logs?after={cursor}").json()["entries"]
        )
        assert "Test connection failed" in fail_logs
        assert app_pw not in fail_logs


def test_sync_log_sanitization_truncation_and_ring_wrap(tmp_path, poppler):
    from paper_hole.email_sync import MAX_LOG_ENTRIES, MAX_LOG_LENGTH

    pdf_root = tmp_path / "pdfs"
    pdf_root.mkdir()
    data_dir = tmp_path / "data"
    scanner = index.Scanner(pdf_root, data_dir)
    vault = CredentialVault(scanner.database, kdf_params=TEST_KDF)
    service = EmailSyncService(
        scanner.database,
        data_dir / "email_pdfs",
        scanner.thumbs,
        scanner,
        vault,
    )

    service._log("hello\r\nworld\x00!")
    service._log("a" * (MAX_LOG_LENGTH + 50))
    first = service.get_logs()
    assert first["entries"][0]["message"] == "hello world !"
    assert len(first["entries"][1]["message"]) == MAX_LOG_LENGTH
    assert first["entries"][1]["message"].endswith("…")

    for i in range(MAX_LOG_ENTRIES + 10):
        service._log(f"line-{i}")
    wrapped = service.get_logs()
    assert len(wrapped["entries"]) == MAX_LOG_ENTRIES
    assert wrapped["oldest_seq"] == 13
    assert wrapped["next_seq"] == MAX_LOG_ENTRIES + 12
    assert wrapped["entries"][0]["seq"] == 13
    assert wrapped["entries"][-1]["message"] == f"line-{MAX_LOG_ENTRIES + 9}"


def test_vault_reset_preserves_accounts_and_cursors_until_password_reentered(tmp_path, poppler):
    pdf_root = tmp_path / "pdfs"
    pdf_root.mkdir()
    data_dir = tmp_path / "data"
    pdf1 = b"%PDF-1.4\nRechnungsnummer 101 Gesamtbetrag 10 EUR"
    pdf2 = b"%PDF-1.4\nRechnungsnummer 102 Gesamtbetrag 20 EUR"
    mailboxes = {
        "[Gmail]/All Mail": (
            9,
            {1: _make_msg("Bill_1.pdf", pdf1, message_id="<r1@test>")},
        )
    }
    fakes: list[FakeImap] = []

    def factory(host, port, ssl_context=None, timeout=None):
        fake = FakeImap(mailboxes, [b'(\\HasNoChildren \\All) "/" "[Gmail]/All Mail"'])
        fakes.append(fake)
        return fake.connect(host, port, ssl_context=ssl_context, timeout=timeout)

    with TestClient(create_app(pdf_root, data_dir)) as client:
        client.app.state.scanner.wait()
        client.app.state.vault._kdf_params = TEST_KDF
        client.app.state.email_sync._imap_factory = factory

        client.post("/api/email/vault/setup", json={"master_password": "first-master-pw"})
        created = client.post(
            "/api/email/accounts",
            json={
                "name": "Gmail",
                "provider": "gmail",
                "username": "u@example.test",
                "password": "old-app-password",
                "lookback_years": 2,
                "trigger_backfill": True,
            },
        )
        assert created.status_code == 201
        acc_id = created.json()["id"]
        assert created.json()["has_password"] is True
        client.app.state.email_sync.wait(timeout=5)
        assert len(client.get("/api/documents").json()["results"]) == 1

        # Add a second account so sync_all() covers all-missing and mixed cases.
        acc2 = client.post(
            "/api/email/accounts",
            json={
                "name": "Second",
                "provider": "gmail",
                "username": "two@example.test",
                "password": "second-app-password",
                "lookback_years": 2,
                "trigger_backfill": False,
            },
        )
        assert acc2.status_code == 201
        acc2_id = acc2.json()["id"]

        # Lock vault; reset requires explicit confirm=True.
        client.post("/api/email/vault/lock")
        assert client.post("/api/email/vault/reset", json={"confirm": False}).status_code == 400
        reset = client.post("/api/email/vault/reset", json={"confirm": True})
        assert reset.status_code == 200 and reset.json()["initialized"] is False

        # Accounts, cursor, and imported PDF remain intact; passwords are cleared.
        accs = {a["id"]: a for a in client.get("/api/email/accounts").json()["accounts"]}
        assert set(accs) == {acc_id, acc2_id}
        assert accs[acc_id]["has_password"] is False
        assert accs[acc_id]["last_sync_status"] == "password_missing"
        assert accs[acc2_id]["has_password"] is False
        assert len(client.get("/api/documents").json()["results"]) == 1

        # New master password; editing metadata without a password keeps password_missing.
        assert (
            client.post(
                "/api/email/vault/setup", json={"master_password": "second-master-pw"}
            ).status_code
            == 201
        )
        meta_upd = client.put(
            f"/api/email/accounts/{acc_id}",
            json={"name": "Renamed Gmail", "lookback_years": 3},
        )
        assert meta_upd.status_code == 200
        assert meta_upd.json()["name"] == "Renamed Gmail"
        assert meta_upd.json()["has_password"] is False
        assert meta_upd.json()["last_sync_status"] == "password_missing"

        # sync_all() when all enabled accounts lack passwords reports password_missing.
        assert client.post(f"/api/email/accounts/{acc_id}/test").status_code == 400
        client.post("/api/email/sync", json={})
        client.app.state.email_sync.wait(timeout=5)
        assert client.get("/api/email/sync").json()["last_status"] == "password_missing"

        # Re-enter password on acc_id only -> clears status and preserves cursor.
        upd = client.put(
            f"/api/email/accounts/{acc_id}",
            json={"password": "new-app-password"},
        )
        assert upd.status_code == 200
        assert upd.json()["has_password"] is True
        assert upd.json()["last_sync_status"] is None

        # Testing saved account with draft folder override tests the draft folders.
        override_test = client.post(
            f"/api/email/accounts/{acc_id}/test",
            json={"folders": ["CustomFolder"]},
        )
        assert override_test.status_code == 200
        assert override_test.json()["folders"] == ["CustomFolder"]

        # Mixed sync_all() (acc_id ready, acc2_id missing) succeeds with status "ok"
        # and resumes acc_id incrementally from UID 2:* (cursor at last_uid=1 preserved).
        mailboxes["[Gmail]/All Mail"][1][2] = _make_msg("Bill_2.pdf", pdf2, message_id="<r2@test>")
        fakes.clear()
        client.post("/api/email/sync", json={})
        client.app.state.email_sync.wait(timeout=5)
        assert client.get("/api/email/sync").json()["last_status"] == "ok"
        assert fakes[0].search_calls[0] == (None, "UID", "2:*")
        assert {d["name"] for d in client.get("/api/documents").json()["results"]} == {
            "Bill_1.pdf",
            "Bill_2.pdf",
        }
        accs_after = {a["id"]: a for a in client.get("/api/email/accounts").json()["accounts"]}
        assert accs_after[acc2_id]["last_sync_status"] == "password_missing"


def test_email_provider_tags_backfill_rescan_and_manual_removal(tmp_path, monkeypatch):
    root = tmp_path / "pdfs"
    root.mkdir()
    data = tmp_path / "data"
    monkeypatch.setattr(index, "extract_pages", lambda pdf: ["Rechnungsnummer 10 Gesamtbetrag 50"])
    monkeypatch.setattr(index, "render_thumbnail", lambda pdf, target: target.write_bytes(b"x"))

    with TestClient(create_app(root, data)) as client:
        db_path = client.app.state.scanner.database
        with index.connect(db_path) as db:
            gmail_acc = db.execute(
                "INSERT INTO email_accounts "
                "(name, provider, host, port, username, password_nonce, password_ct, created_at) "
                "VALUES ('G', 'gmail', 'imap.gmail.com', 993, 'g@test', X'', X'', 1)"
            ).lastrowid
            icloud_acc = db.execute(
                "INSERT INTO email_accounts "
                "(name, provider, host, port, username, password_nonce, password_ct, created_at) "
                "VALUES ('I', 'icloud', 'imap.mail.me.com', 993, 'i@test', X'', X'', 1)"
            ).lastrowid
            custom_acc = db.execute(
                "INSERT INTO email_accounts "
                "(name, provider, host, port, username, password_nonce, password_ct, created_at) "
                "VALUES ('C', 'custom', 'imap.example.test', 993, 'c@test', X'', X'', 1)"
            ).lastrowid

            gmail_doc = index.store(
                db, "1/a/g.pdf", 10, 100, ["Rechnungsnummer 1 Gesamtbetrag 10"], source="email"
            )
            icloud_doc = index.store(
                db, "2/b/i.pdf", 10, 200, ["Rechnungsnummer 2 Gesamtbetrag 20"], source="email"
            )
            custom_doc = index.store(
                db, "3/c/c.pdf", 10, 300, ["Rechnungsnummer 3 Gesamtbetrag 30"], source="email"
            )
            for doc_id, acc_id, fname in (
                (gmail_doc, gmail_acc, "g.pdf"),
                (icloud_doc, icloud_acc, "i.pdf"),
                (custom_doc, custom_acc, "c.pdf"),
            ):
                db.execute(
                    "INSERT INTO document_email_meta "
                    "(doc_id, account_id, folder, uid, original_filename, imported_at) "
                    "VALUES (?, ?, 'INBOX', 1, ?, 1)",
                    (doc_id, acc_id, fname),
                )

        # Simulate startup upgrade: backfills pre-existing Gmail/iCloud docs, skips custom IMAP.
        index.create(db_path)
        by_id = {d["id"]: d["tags"] for d in client.get("/api/documents").json()["results"]}
        assert "google-mail" in by_id[gmail_doc]
        assert "icloud-mail" in by_id[icloud_doc]
        assert "google-mail" not in by_id[custom_doc]
        assert "icloud-mail" not in by_id[custom_doc]

        # RULES_VERSION re-tagging (tags_version = 0) preserves source='provider' tags.
        with index.connect(db_path) as db:
            db.execute("UPDATE documents SET tags_version = 0")
        client.post("/api/scan")
        client.app.state.scanner.wait()
        by_id = {d["id"]: d["tags"] for d in client.get("/api/documents").json()["results"]}
        assert "google-mail" in by_id[gmail_doc]
        assert "icloud-mail" in by_id[icloud_doc]

        # Manual removal sets source='removed' and survives backfill and rescans.
        deleted = client.delete(f"/api/documents/{gmail_doc}/tags/google-mail")
        assert deleted.status_code == 200
        assert "google-mail" not in deleted.json()["tags"]
        index.create(db_path)
        with index.connect(db_path) as db:
            db.execute("UPDATE documents SET tags_version = 0 WHERE id = ?", (gmail_doc,))
            row = db.execute(
                "SELECT source FROM document_tags WHERE doc_id = ? AND tag = 'google-mail'",
                (gmail_doc,),
            ).fetchone()
            assert row["source"] == "removed"
        client.post("/api/scan")
        client.app.state.scanner.wait()
        by_id = {d["id"]: d["tags"] for d in client.get("/api/documents").json()["results"]}
        assert "google-mail" not in by_id[gmail_doc]

        # Manual re-add restores the tag as source='manual'.
        readded = client.post(f"/api/documents/{gmail_doc}/tags", json={"tag": "google-mail"})
        assert readded.status_code == 200
        assert "google-mail" in readded.json()["tags"]
        with index.connect(db_path) as db:
            row = db.execute(
                "SELECT source FROM document_tags WHERE doc_id = ? AND tag = 'google-mail'",
                (gmail_doc,),
            ).fetchone()
            assert row["source"] == "manual"

        # Provider changes via update_account() swap source='provider' tags and keep overrides.
        assert (
            client.post(
                "/api/email/vault/setup", json={"master_password": "provider-test-pw"}
            ).status_code
            == 201
        )
        # Keep manual 'google-mail' on gmail_doc; mark 'icloud-mail' removed on custom_doc.
        assert client.delete(f"/api/documents/{custom_doc}/tags/icloud-mail").status_code == 200

        # custom -> gmail tags custom_doc with google-mail and bumps revision.
        rev_before = client.app.state.scanner.status()["revision"]
        assert (
            client.put(
                f"/api/email/accounts/{custom_acc}",
                json={"provider": "gmail"},
            ).status_code
            == 200
        )
        assert client.app.state.scanner.status()["revision"] > rev_before
        by_id = {d["id"]: d["tags"] for d in client.get("/api/documents").json()["results"]}
        assert "google-mail" in by_id[custom_doc]
        assert "icloud-mail" not in by_id[custom_doc]

        # gmail -> icloud replaces google-mail (provider) with icloud-mail, respecting removed.
        rev_before = client.app.state.scanner.status()["revision"]
        assert (
            client.put(
                f"/api/email/accounts/{custom_acc}",
                json={"provider": "icloud"},
            ).status_code
            == 200
        )
        assert client.app.state.scanner.status()["revision"] > rev_before
        by_id = {d["id"]: d["tags"] for d in client.get("/api/documents").json()["results"]}
        assert "google-mail" not in by_id[custom_doc]
        assert "icloud-mail" not in by_id[custom_doc]  # removed override respected

        # On gmail_doc (manual 'google-mail'), gmail -> icloud adds icloud-mail and keeps manual.
        rev_before = client.app.state.scanner.status()["revision"]
        assert (
            client.put(
                f"/api/email/accounts/{gmail_acc}",
                json={"provider": "icloud"},
            ).status_code
            == 200
        )
        assert client.app.state.scanner.status()["revision"] > rev_before
        by_id = {d["id"]: d["tags"] for d in client.get("/api/documents").json()["results"]}
        assert {"google-mail", "icloud-mail"} <= set(by_id[gmail_doc])

        # icloud -> custom drops source='provider' icloud-mail, keeps manual google-mail.
        rev_before = client.app.state.scanner.status()["revision"]
        assert (
            client.put(
                f"/api/email/accounts/{gmail_acc}",
                json={"provider": "custom", "host": "imap.example.test", "port": 993},
            ).status_code
            == 200
        )
        assert client.app.state.scanner.status()["revision"] > rev_before
        by_id = {d["id"]: d["tags"] for d in client.get("/api/documents").json()["results"]}
        assert "google-mail" in by_id[gmail_doc]
        assert "icloud-mail" not in by_id[gmail_doc]
