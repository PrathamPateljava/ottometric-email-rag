"""Parse emails from standard formats into :class:`emailrag.models.Email`.

Supported inputs:
* ``.eml`` files (RFC 5322 / MIME) – one email per file
* ``.mbox`` files – the export format of Gmail Takeout, Thunderbird, Apple Mail
* a directory containing any mix of the above (searched recursively)

Gmail API ingestion lives in :mod:`emailrag.ingest.gmail` and reuses
:func:`parse_message` on the raw RFC 822 bytes Gmail returns.
"""

from __future__ import annotations

import email
import email.policy
import hashlib
import html
import logging
import mailbox
import re
from collections.abc import Iterator
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import getaddresses, parseaddr, parsedate_to_datetime
from pathlib import Path

from ..models import Attachment, Email
from .attachments import extract_text

log = logging.getLogger(__name__)

# "On Tue, Oct 3, 2026 at 9:14 AM Sarah Chen <sarah@x.com> wrote:" and similar
_REPLY_HEADER = re.compile(r"^\s*On .{5,200}wrote:\s*$", re.IGNORECASE | re.MULTILINE)
_FORWARD_MARKERS = ("-----Original Message-----", "________________________________")


def html_to_text(raw: str) -> str:
    """Very small HTML → text converter (no external dependency)."""
    raw = re.sub(r"(?is)<(script|style).*?>.*?</\1>", " ", raw)
    raw = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>|</tr>", "\n", raw)
    raw = re.sub(r"<[^>]+>", " ", raw)
    text = html.unescape(raw)
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()


def strip_quoted_reply(body: str) -> str:
    """Remove the quoted history from a reply so each email is embedded once.

    The quoted text is already stored as its own (earlier) email; keeping it
    would duplicate content and skew retrieval towards long threads.
    """
    cut = len(body)
    match = _REPLY_HEADER.search(body)
    if match:
        cut = min(cut, match.start())
    for marker in _FORWARD_MARKERS:
        idx = body.find(marker)
        if idx != -1:
            cut = min(cut, idx)
    kept = [ln for ln in body[:cut].splitlines() if not ln.lstrip().startswith(">")]
    text = "\n".join(kept).strip()
    return text or body.strip()  # never return empty if everything was "quoted"


def _decode_part(part: EmailMessage) -> str:
    try:
        return part.get_content()
    except Exception:
        payload = part.get_payload(decode=True) or b""
        return payload.decode(part.get_content_charset() or "utf-8", errors="replace")


def _body_and_attachments(msg: EmailMessage) -> tuple[str, list[Attachment]]:
    plain: list[str] = []
    html_parts: list[str] = []
    attachments: list[Attachment] = []

    for part in msg.walk():
        if part.is_multipart():
            continue
        filename = part.get_filename()
        disposition = part.get_content_disposition()
        ctype = part.get_content_type()
        if filename or disposition == "attachment":
            data = part.get_payload(decode=True) or b""
            name = filename or "attachment"
            attachments.append(Attachment(name, ctype, extract_text(name, ctype, data)))
        elif ctype == "text/plain":
            plain.append(_decode_part(part))
        elif ctype == "text/html":
            html_parts.append(_decode_part(part))

    body = "\n".join(plain) if plain else html_to_text("\n".join(html_parts))
    return strip_quoted_reply(body), attachments


def _parse_date(value: str | None) -> datetime:
    if value:
        try:
            dt = parsedate_to_datetime(value)
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except (TypeError, ValueError):
            pass
    log.warning("Missing/invalid Date header (%r); using epoch", value)
    return datetime.fromtimestamp(0, tz=timezone.utc)


def parse_message(
    msg: EmailMessage, link: str | None = None, source: str = "file", fallback_id: str | None = None
) -> Email:
    """Convert a parsed MIME message into an :class:`Email`."""
    sender_name, sender_email = parseaddr(str(msg.get("From", "")))
    recipients = [
        addr for _, addr in getaddresses([str(v) for v in msg.get_all("To", []) + msg.get_all("Cc", [])]) if addr
    ]
    body, attachments = _body_and_attachments(msg)
    subject = str(msg.get("Subject", "") or "(no subject)").strip()
    message_id = str(msg.get("Message-ID", "") or "").strip()
    if not message_id:
        # Stable synthetic id so re-ingesting the same file is idempotent.
        message_id = fallback_id or hashlib.sha1(
            f"{sender_email}|{subject}|{msg.get('Date')}|{body[:200]}".encode()
        ).hexdigest()
    refs = str(msg.get("References", "") or "").split()
    thread_id = refs[0] if refs else str(msg.get("In-Reply-To", "") or "") or message_id

    return Email(
        message_id=message_id,
        sender_name=sender_name or sender_email,
        sender_email=sender_email.lower(),
        recipients=[r.lower() for r in recipients],
        subject=subject,
        body=body,
        sent_at=_parse_date(msg.get("Date")),
        thread_id=thread_id,
        link=link,
        source=source,
        attachments=attachments,
    )


def parse_bytes(raw: bytes, link: str | None = None, source: str = "file") -> Email:
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    return parse_message(msg, link=link, source=source)  # type: ignore[arg-type]


def iter_eml(path: Path) -> Iterator[Email]:
    yield parse_bytes(path.read_bytes(), link=path.resolve().as_uri())


def iter_mbox(path: Path) -> Iterator[Email]:
    box = mailbox.mbox(str(path), factory=lambda f: email.message_from_binary_file(f, policy=email.policy.default))
    for idx, msg in enumerate(box):
        link = f"{path.resolve().as_uri()}#{idx}"
        try:
            yield parse_message(msg, link=link)  # type: ignore[arg-type]
        except Exception as exc:
            log.warning("Skipping unparseable message %d in %s: %s", idx, path, exc)


def iter_emails(path: Path) -> Iterator[Email]:
    """Yield every email found at ``path`` (file or directory)."""
    path = Path(path)
    if path.is_dir():
        for child in sorted(path.rglob("*")):
            if child.suffix.lower() in {".eml", ".mbox"}:
                yield from iter_emails(child)
    elif path.suffix.lower() == ".eml":
        yield from iter_eml(path)
    elif path.suffix.lower() == ".mbox":
        yield from iter_mbox(path)
    else:
        raise ValueError(f"Unsupported email source: {path}")
