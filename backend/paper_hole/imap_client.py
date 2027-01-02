"""TLS-enforced, read-only IMAP client and provider folder resolution.

Never logs passwords, keys, or raw IMAP LOGIN commands.
"""

import contextlib
import imaplib
import re
import ssl
from collections.abc import Callable
from datetime import date
from typing import Any

PROVIDERS: dict[str, dict[str, Any]] = {
    "gmail": {"host": "imap.gmail.com", "port": 993},
    "icloud": {"host": "imap.mail.me.com", "port": 993},
    "custom": {"host": "", "port": 993},
}

ICLOUD_EXCLUDED_FOLDERS = frozenset({"junk", "deleted messages", "trash", "drafts", "notes"})
ICLOUD_EXCLUDED_FLAGS = frozenset({r"\junk", r"\trash", r"\drafts", r"\noselect"})
ICLOUD_PRIORITY_FOLDERS = ("INBOX", "Archive", "Sent Messages")

_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_LIST_RE = re.compile(r'^\((?P<flags>[^)]*)\)\s+(?:"(?P<delim>(?:\\.|[^"])*)"|NIL)\s+(?P<name>.+)$')
_UIDVALIDITY_RE = re.compile(r"UIDVALIDITY\s+(\d+)", re.IGNORECASE)


class ImapError(Exception):
    """Sanitized IMAP connection or protocol error (never contains secrets)."""


def format_imap_date(day: date) -> str:
    """Format a date as locale-independent RFC 3501 DD-Mon-YYYY."""
    return f"{day.day:02d}-{_MONTHS[day.month - 1]}-{day.year}"


def quote_mailbox(name: str) -> str:
    """Quote an IMAP mailbox name if needed, escaping backslashes and quotes."""
    if not name or any(ch in name for ch in ' "\\(){}%*[]'):
        escaped = name.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return name


def _unquote_imap(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
        inner = value[1:-1]
        return inner.replace('\\"', '"').replace("\\\\", "\\")
    return value


def parse_list_line(line: bytes | str) -> tuple[set[str], str, str] | None:
    """Parse one RFC 3501 LIST response line into (flags, delimiter, mailbox)."""
    text = line.decode("utf-8", errors="replace") if isinstance(line, bytes) else line
    match = _LIST_RE.match(text.strip())
    if not match:
        return None
    flags = {flag.lower() for flag in match.group("flags").split() if flag}
    delim = match.group("delim") or "/"
    delim = delim.replace('\\"', '"').replace("\\\\", "\\")
    name = _unquote_imap(match.group("name"))
    if not name:
        return None
    return flags, delim, name


def _is_excluded_folder(flags: set[str], delim: str, name: str) -> bool:
    if flags & ICLOUD_EXCLUDED_FLAGS:
        return True
    full = name.casefold().strip()
    if full in ICLOUD_EXCLUDED_FOLDERS:
        return True
    parts = name.split(delim) if delim else [name]
    return any(part.casefold().strip() in ICLOUD_EXCLUDED_FOLDERS for part in parts)


def resolve_folders(
    listed: list[tuple[set[str], str, str]],
    provider: str,
    custom_folders: list[str] | None = None,
) -> list[str]:
    """Select folders to scan for the given provider."""
    explicit = [folder.strip() for folder in (custom_folders or []) if folder.strip()]
    if explicit:
        return list(dict.fromkeys(explicit))

    if provider == "gmail":
        for flags, _, name in listed:
            if name.casefold() == "[gmail]/all mail" and r"\noselect" not in flags:
                return [name]
        for flags, _, name in listed:
            if r"\all" in flags and r"\noselect" not in flags:
                return [name]
        return ["[Gmail]/All Mail"]

    selectable = [
        name for flags, delim, name in listed if not _is_excluded_folder(flags, delim, name)
    ]
    if not selectable:
        return ["INBOX"]

    by_cf: dict[str, str] = {}
    for name in selectable:
        by_cf.setdefault(name.casefold(), name)

    ordered: list[str] = []
    seen_cf: set[str] = set()
    priority = ICLOUD_PRIORITY_FOLDERS if provider == "icloud" else ("INBOX",)
    for target in priority:
        key = target.casefold()
        if key in by_cf:
            ordered.append(by_cf[key])
            seen_cf.add(key)

    rest = sorted((name for name in selectable if name.casefold() not in seen_cf), key=str.casefold)
    ordered.extend(rest)
    return ordered


def connect_imap(
    host: str,
    port: int,
    username: str,
    password: str,
    *,
    timeout: float = 30.0,
    imap_factory: Callable[..., Any] = imaplib.IMAP4_SSL,
) -> Any:
    """Open a verified TLS IMAP4_SSL connection and authenticate.

    Raises ImapError with a sanitized message on failure.
    """
    clean_host = host.strip()
    if not clean_host:
        raise ImapError("IMAP host is required")
    ctx = ssl.create_default_context()
    ctx.check_hostname = True
    ctx.verify_mode = ssl.CERT_REQUIRED

    try:
        conn = imap_factory(clean_host, int(port), ssl_context=ctx, timeout=timeout)
    except Exception as exc:
        raise ImapError(f"IMAP TLS connection failed: {type(exc).__name__}") from None

    try:
        status, _ = conn.login(username, password)
        if status != "OK":
            raise ImapError("IMAP authentication rejected")
    except ImapError:
        _safe_logout(conn)
        raise
    except imaplib.IMAP4.error:
        _safe_logout(conn)
        raise ImapError("IMAP authentication failed") from None
    except Exception as exc:
        _safe_logout(conn)
        raise ImapError(f"IMAP login error: {type(exc).__name__}") from None
    return conn


def _safe_logout(conn: Any) -> None:
    with contextlib.suppress(Exception):
        conn.logout()


def list_folders(conn: Any) -> list[tuple[set[str], str, str]]:
    """List mailboxes from an authenticated IMAP connection."""
    status, data = conn.list()
    if status != "OK" or not data:
        return []
    parsed: list[tuple[set[str], str, str]] = []
    for item in data:
        if isinstance(item, tuple) and len(item) >= 2:
            head = (
                item[0].decode("utf-8", errors="replace")
                if isinstance(item[0], bytes)
                else str(item[0])
            )
            tail = (
                item[1].decode("utf-8", errors="replace")
                if isinstance(item[1], bytes)
                else str(item[1])
            )
            raw = re.sub(r"\{\d+\}\s*$", f'"{tail}"', head)
        elif isinstance(item, tuple):
            raw = item[0]
        elif isinstance(item, (bytes, str)):
            raw = item
        else:
            continue
        entry = parse_list_line(raw)
        if entry is not None:
            parsed.append(entry)
    return parsed


def select_readonly(conn: Any, mailbox: str) -> int:
    """Select a mailbox strictly read-only and return its integer UIDVALIDITY."""
    quoted = quote_mailbox(mailbox)
    status, _ = conn.select(quoted, readonly=True)
    if status != "OK":
        raise ImapError(f"Could not select folder {mailbox}")

    _, resp = conn.response("UIDVALIDITY")
    if resp:
        for item in resp:
            if item is not None:
                text = (
                    item.decode("ascii", errors="ignore") if isinstance(item, bytes) else str(item)
                )
                match = re.search(r"\d+", text)
                if match:
                    return int(match.group(0))

    st_status, st_data = conn.status(quoted, "(UIDVALIDITY)")
    if st_status == "OK" and st_data:
        for item in st_data:
            if item is not None:
                text = (
                    item.decode("utf-8", errors="ignore") if isinstance(item, bytes) else str(item)
                )
                match = _UIDVALIDITY_RE.search(text)
                if match:
                    return int(match.group(1))
    raise ImapError(f"Folder {mailbox} did not report UIDVALIDITY")


def search_uids(
    conn: Any,
    *,
    since_date: date | None = None,
    min_uid: int | None = None,
) -> list[int]:
    """Search for message UIDs incrementally or since a lookback date."""
    if min_uid is not None:
        status, data = conn.uid("SEARCH", None, "UID", f"{min_uid + 1}:*")
    elif since_date is not None:
        status, data = conn.uid("SEARCH", None, "SINCE", format_imap_date(since_date))
    else:
        status, data = conn.uid("SEARCH", None, "ALL")

    if status != "OK":
        raise ImapError("IMAP UID search failed")
    if not data or not data[0]:
        return []
    raw = data[0].decode("ascii", errors="ignore") if isinstance(data[0], bytes) else str(data[0])
    uids: set[int] = set()
    for token in raw.split():
        if token.isdigit():
            uid = int(token)
            if uid > 0 and (min_uid is None or uid > min_uid):
                uids.add(uid)
    return sorted(uids)


def fetch_raw_message(conn: Any, uid: int) -> bytes | None:
    """Fetch raw RFC 822 message bytes read-only using BODY.PEEK[]."""
    status, data = conn.uid("FETCH", str(uid), "(BODY.PEEK[])")
    if status != "OK" or not data:
        return None
    for item in data:
        if isinstance(item, tuple) and len(item) >= 2 and isinstance(item[1], (bytes, bytearray)):
            return bytes(item[1])
    return None
