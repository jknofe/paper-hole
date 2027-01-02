"""Tests for IMAP MIME parsing, %PDF- check, exclusion patterns, and Sicherungsschein keep."""

from email.message import EmailMessage

import pytest

from paper_hole.email_filter import (
    DEFAULT_EXCLUSION_PATTERNS,
    extract_pdf_attachments,
    sanitize_filename,
    should_exclude_filename,
)

VALID_PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n"


def _build_email(attachments: list[tuple[str, bytes, str, str, str | None]], **headers) -> bytes:
    msg = EmailMessage()
    msg["From"] = headers.get("From", "billing@example.test")
    msg["Subject"] = headers.get("Subject", "Ihre Rechnung")
    msg["Date"] = headers.get("Date", "Mon, 15 Jun 2026 10:30:00 +0200")
    msg["Message-ID"] = headers.get("Message-ID", "<msg-1@example.test>")
    msg.set_content("See attached.")
    for filename, data, maintype, subtype, disposition in attachments:
        if disposition == "inline":
            msg.add_attachment(
                data,
                maintype=maintype,
                subtype=subtype,
                filename=filename,
                disposition="inline",
                cid="<inline-1@example.test>",
            )
        else:
            msg.add_attachment(
                data,
                maintype=maintype,
                subtype=subtype,
                filename=filename,
            )
    return msg.as_bytes()


def test_matches_pdf_by_extension_not_content_type_and_checks_magic():
    raw = _build_email(
        [
            ("Rechnung_2026.pdf", VALID_PDF, "application", "octet-stream", "attachment"),
            ("inline_bill.PDF", VALID_PDF, "binary", "octet-stream", "inline"),
            ("fake.pdf", b"not actually a pdf", "application", "pdf", "attachment"),
            ("noext", VALID_PDF, "application", "pdf", "attachment"),
            ("logo.png", b"\x89PNG\r\n\x1a\n", "image", "png", "inline"),
            ("disguised.pdf", b"\xff\xd8\xff\xe0", "image", "jpeg", "inline"),
        ]
    )
    meta, accepted, skipped = extract_pdf_attachments(raw)
    assert meta.message_id == "<msg-1@example.test>"
    assert meta.sender == "billing@example.test"
    assert meta.subject == "Ihre Rechnung"
    assert meta.date_iso is not None and meta.date_iso.startswith("2026-06-15T08:30:00")
    assert [att.filename for att in accepted] == ["Rechnung_2026.pdf", "inline_bill.PDF"]
    reasons = {item.filename: item.reason for item in skipped}
    assert reasons["fake.pdf"] == "invalid_pdf_header"
    assert reasons["noext"] == "inline_non_pdf" or reasons["noext"] == "not_pdf_extension"
    assert reasons["logo.png"] == "inline_image"
    assert reasons["disguised.pdf"] == "inline_image"


@pytest.mark.parametrize(
    "filename",
    [
        "AGB.pdf",
        "Unsere_AGB_2026.pdf",
        "Rechnung-AGB.pdf",
        "Widerruf.pdf",
        "Widerrufsbelehrung_2026.pdf",
        "Datenschutz.pdf",
        "Datenschutzerklärung.pdf",
        "Terms_and_Conditions.pdf",
        "Nutzungsbedingungen.pdf",
        "Formblatt Pauschalreise.pdf",
        "Formblatt-Pauschalreise-2026.pdf",
        "Allgemeine Reisebedingungen.pdf",
        "Retourenlabel.pdf",
        "Ruecksendeetikett_DHL.pdf",
        "Rücksendeetikett.pdf",
        "Ru\u0308cksendeetikett.pdf",
        "return-label-123.pdf",
        "Kleinanzeigen Verkaufsschild.pdf",
        "Optionsbestaetigung.pdf",
        "Optionsbestätigung_Sommer.pdf",
        "Optionsbesta\u0308tigung.pdf",
        "Urlaubsplan_2026.pdf",
    ],
)
def test_default_exclusion_patterns(filename):
    assert should_exclude_filename(filename, DEFAULT_EXCLUSION_PATTERNS) is not None


@pytest.mark.parametrize(
    "filename",
    [
        "Sicherungsschein.pdf",
        "Reisepreissicherungsschein_2026.pdf",
        "Sicherungsschein_und_AGB.pdf",
        "determine.pdf",
        "Tagblatt_Ausgabe.pdf",
        "Rechnung_12345.pdf",
    ],
)
def test_keep_sicherungsschein_and_avoid_short_pattern_collisions(filename):
    assert should_exclude_filename(filename, DEFAULT_EXCLUSION_PATTERNS) is None


def test_custom_exclusion_patterns_and_filename_sanitization():
    raw = _build_email(
        [
            ("Newsletter_2026.pdf", VALID_PDF, "application", "octet-stream", "attachment"),
            ("Rechnung.pdf", VALID_PDF, "application", "octet-stream", "attachment"),
        ]
    )
    _, accepted, skipped = extract_pdf_attachments(raw, exclusion_patterns=["newsletter"])
    assert [att.filename for att in accepted] == ["Rechnung.pdf"]
    assert skipped[0].reason == "excluded:newsletter"

    assert sanitize_filename("../../evil/bill.pdf") == "bill.pdf"
    assert sanitize_filename("a\\b\\invoice.pdf") == "invoice.pdf"
    assert sanitize_filename("...hidden.pdf") == "hidden.pdf"
    assert sanitize_filename("x" * 250 + ".pdf").endswith(".pdf")
    assert len(sanitize_filename("x" * 250 + ".pdf")) <= 180
