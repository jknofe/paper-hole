"""Email MIME parsing, PDF magic verification, and attachment filtering."""

import email
import email.policy
import hashlib
import re
import time
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC
from email.header import decode_header, make_header
from email.utils import parsedate_to_datetime
from pathlib import PurePosixPath

PDF_MAGIC = b"%PDF-"
MAX_ATTACHMENT_BYTES = 50 * 1024 * 1024
MAX_FILENAME_LENGTH = 180
MIN_VALID_YEAR = 1980

DEFAULT_EXCLUSION_PATTERNS: tuple[str, ...] = (
    "AGB",
    "Widerruf",
    "Datenschutz",
    "Terms",
    "Nutzungsbedingungen",
    "Formblatt Pauschalreise",
    "Allgemeine Reisebedingungen",
    "Retourenlabel",
    "Ruecksendeetikett",
    "return-label",
    "Kleinanzeigen Verkaufsschild.pdf",
    "Optionsbestaetigung",
    "Urlaubsplan",
)

DEFAULT_KEEP_PATTERNS: tuple[str, ...] = ("Sicherungsschein",)

_UMLAUT_MAP = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})
_SEP_RE = re.compile(r"[-_.\s/]+")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]+")


@dataclass(frozen=True)
class EmailMetadata:
    message_id: str
    sender: str
    subject: str
    date_iso: str | None
    date_ns: int | None


@dataclass(frozen=True)
class ExtractedAttachment:
    filename: str
    safe_filename: str
    data: bytes
    sha256: str


@dataclass(frozen=True)
class SkippedAttachment:
    filename: str
    reason: str


def _normalize_match(text: str, *, strip_pdf: bool = True) -> str:
    value = unicodedata.normalize("NFC", text.strip()).lower()
    if strip_pdf and value.endswith(".pdf"):
        value = value[:-4]
    value = value.translate(_UMLAUT_MAP)
    value = unicodedata.normalize("NFKD", value)
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    return _SEP_RE.sub(" ", value).strip()


def should_exclude_filename(
    filename: str,
    exclusion_patterns: Sequence[str] = DEFAULT_EXCLUSION_PATTERNS,
    keep_patterns: Sequence[str] = DEFAULT_KEEP_PATTERNS,
) -> str | None:
    """Return the matched exclusion pattern, or None if the attachment is kept.

    Keep patterns (e.g. Sicherungsschein) always take priority over exclusions.
    Short single-token exclusion patterns require word boundaries to avoid false
    positives inside unrelated words.
    """
    norm_name = _normalize_match(filename, strip_pdf=True)
    if not norm_name:
        return None

    for keep in keep_patterns:
        norm_keep = _normalize_match(keep, strip_pdf=True)
        if norm_keep and norm_keep in norm_name:
            return None

    for pattern in exclusion_patterns:
        raw = pattern.strip()
        if not raw:
            continue
        norm_pat = _normalize_match(raw, strip_pdf=True)
        if not norm_pat:
            continue
        if len(norm_pat) <= 5 and " " not in norm_pat:
            if re.search(rf"(?<![a-z0-9]){re.escape(norm_pat)}(?![a-z0-9])", norm_name):
                return raw
        elif norm_pat in norm_name:
            return raw
    return None


def sanitize_filename(filename: str) -> str:
    """Produce a safe basename ending in .pdf suitable for local disk storage."""
    cleaned = _CTRL_RE.sub("", filename.replace("\\", "/"))
    base = PurePosixPath(cleaned).name.strip().lstrip(".")
    if not base:
        return "document.pdf"
    if not base.lower().endswith(".pdf"):
        base = f"{base}.pdf"
    if len(base) > MAX_FILENAME_LENGTH:
        stem = base[:-4][: MAX_FILENAME_LENGTH - 4].rstrip(" .-_") or "document"
        base = f"{stem}.pdf"
    return base


def _decode_header_value(value: str | None) -> str:
    if not value:
        return ""
    try:
        decoded = str(make_header(decode_header(value)))
    except Exception:
        decoded = value
    return _CTRL_RE.sub(" ", decoded).strip()


def _parse_date(value: str | None) -> tuple[str | None, int | None]:
    if not value:
        return None, None
    try:
        dt = parsedate_to_datetime(value)
    except Exception:
        return None, None
    if dt is None:
        return None, None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    dt_utc = dt.astimezone(UTC)
    max_ts = time.time() + 86400
    ts = dt_utc.timestamp()
    if dt_utc.year < MIN_VALID_YEAR or ts > max_ts:
        return None, None
    return dt_utc.isoformat(), int(ts * 1_000_000_000)


def _part_filename(part: email.message.Message) -> str:
    filename = part.get_filename()
    if not filename:
        return ""
    if "=?" in filename:
        return _decode_header_value(filename)
    return _CTRL_RE.sub("", filename).strip()


def extract_pdf_attachments(
    raw_message: bytes,
    exclusion_patterns: Sequence[str] | None = None,
    keep_patterns: Sequence[str] = DEFAULT_KEEP_PATTERNS,
) -> tuple[EmailMetadata, list[ExtractedAttachment], list[SkippedAttachment]]:
    """Parse a raw RFC 822 message and return metadata, accepted PDFs, and skips.

    Matches PDFs strictly by ``.pdf`` filename extension (ignoring Content-Type
    so ``application/octet-stream`` invoices are kept) and verifies the ``%PDF-``
    header magic bytes. Inline images are always excluded.
    """
    patterns = DEFAULT_EXCLUSION_PATTERNS if exclusion_patterns is None else exclusion_patterns
    msg = email.message_from_bytes(raw_message, policy=email.policy.default)
    date_iso, date_ns = _parse_date(msg.get("Date"))
    metadata = EmailMetadata(
        message_id=_decode_header_value(msg.get("Message-ID")),
        sender=_decode_header_value(msg.get("From")),
        subject=_decode_header_value(msg.get("Subject")),
        date_iso=date_iso,
        date_ns=date_ns,
    )

    accepted: list[ExtractedAttachment] = []
    skipped: list[SkippedAttachment] = []

    for part in msg.walk():
        if part.is_multipart():
            continue
        maintype = part.get_content_maintype()
        filename = _part_filename(part)
        if maintype == "image":
            skipped.append(SkippedAttachment(filename or "inline-image", "inline_image"))
            continue
        if not filename or not filename.lower().endswith(".pdf"):
            if part.get_content_disposition() == "inline" or part.get("Content-ID"):
                skipped.append(SkippedAttachment(filename or "inline", "inline_non_pdf"))
            elif filename:
                skipped.append(SkippedAttachment(filename, "not_pdf_extension"))
            continue

        matched = should_exclude_filename(filename, patterns, keep_patterns)
        if matched is not None:
            skipped.append(SkippedAttachment(filename, f"excluded:{matched}"))
            continue

        payload = part.get_payload(decode=True)
        if not payload:
            skipped.append(SkippedAttachment(filename, "empty_payload"))
            continue
        if len(payload) > MAX_ATTACHMENT_BYTES:
            skipped.append(SkippedAttachment(filename, "too_large"))
            continue
        if not payload.startswith(PDF_MAGIC):
            skipped.append(SkippedAttachment(filename, "invalid_pdf_header"))
            continue

        accepted.append(
            ExtractedAttachment(
                filename=filename,
                safe_filename=sanitize_filename(filename),
                data=payload,
                sha256=hashlib.sha256(payload).hexdigest(),
            )
        )

    return metadata, accepted, skipped
