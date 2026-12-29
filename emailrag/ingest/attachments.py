"""Extract searchable text from email attachments.

Supported: PDF (pypdf), DOCX (python-docx), and text-like types
(txt, csv, md, json, html). Anything else is recorded with empty text so the
email still shows that the attachment existed.
"""

from __future__ import annotations

import io
import logging
import re

log = logging.getLogger(__name__)

_TEXT_EXTS = {".txt", ".csv", ".md", ".json", ".log", ".tsv"}


def _ext(filename: str) -> str:
    dot = filename.rfind(".")
    return filename[dot:].lower() if dot != -1 else ""


def _pdf_text(data: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    return "\n".join((page.extract_text() or "") for page in reader.pages)


def _docx_text(data: bytes) -> str:
    import docx

    document = docx.Document(io.BytesIO(data))
    parts = [p.text for p in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            parts.append(" | ".join(cell.text for cell in row.cells))
    return "\n".join(parts)


def _html_text(data: bytes) -> str:
    from .parsers import html_to_text

    return html_to_text(data.decode("utf-8", errors="replace"))


def extract_text(filename: str, content_type: str, data: bytes) -> str:
    """Return the plain text of an attachment, or "" if unsupported/unreadable."""
    ext = _ext(filename)
    ctype = (content_type or "").lower()
    try:
        if ext == ".pdf" or ctype == "application/pdf":
            text = _pdf_text(data)
        elif ext == ".docx" or "wordprocessingml" in ctype:
            text = _docx_text(data)
        elif ext in {".html", ".htm"} or ctype == "text/html":
            text = _html_text(data)
        elif ext in _TEXT_EXTS or ctype.startswith("text/"):
            text = data.decode("utf-8", errors="replace")
        else:
            log.info("Skipping unsupported attachment %s (%s)", filename, content_type)
            return ""
    except Exception as exc:  # corrupt files must not break ingestion
        log.warning("Could not extract %s: %s", filename, exc)
        return ""
    return re.sub(r"[ \t]+", " ", text).strip()
