"""Split emails (and their attachments) into embedding-sized chunks.

Design notes
------------
* Most emails are short, so the common case is **one chunk per email**.
* Every chunk is prefixed with a compact header (subject, sender, date).
  Without it a chunk such as "Sounds good, let's cut it by 10%" carries no
  signal about *who* said it or *what* it refers to – both of which the
  example questions depend on ("What did Sarah say about the Q4 budget?").
* Long bodies/attachments are split on paragraph boundaries into windows of
  ``chunk_words`` words with ``chunk_overlap_words`` of overlap. Word counts
  are a cheap, tokenizer-independent proxy (~1.3 tokens/word for English).
"""

from __future__ import annotations

import re

from .config import get_settings
from .models import Chunk, Email


def _header(mail: Email, attachment: str | None = None) -> str:
    lines = [
        f"Subject: {mail.subject}",
        f"From: {mail.sender_name} <{mail.sender_email}>",
        f"Date: {mail.sent_at:%Y-%m-%d}",
    ]
    if attachment:
        lines.append(f"Attachment: {attachment}")
    return "\n".join(lines)


def _n_words(text: str) -> int:
    return len(text.split())


def _split_words(text: str, size: int, overlap: int) -> list[str]:
    """Greedy paragraph packing into ~``size``-word windows with overlap.

    Paragraphs (and line breaks inside them, e.g. bullet lists) are kept
    intact; only a paragraph longer than a whole window is cut by words.
    """
    units: list[str] = []
    for para in (p.strip() for p in re.split(r"\n\s*\n", text)):
        if not para:
            continue
        words = para.split()
        if len(words) <= size:
            units.append(para)
        else:
            units += [" ".join(words[i : i + size]) for i in range(0, len(words), size - overlap)]

    windows: list[str] = []
    current: list[str] = []
    for unit in units:
        if current and sum(map(_n_words, current)) + _n_words(unit) > size:
            windows.append("\n\n".join(current))
            tail = current[-1].split()[-overlap:] if overlap else []
            current = [" ".join(tail)] if tail else []
        current.append(unit)
    if current:
        windows.append("\n\n".join(current))
    return windows


def chunk_email(mail: Email) -> list[Chunk]:
    s = get_settings()
    chunks: list[Chunk] = []
    header = _header(mail)
    body = mail.body.strip() or "(empty body)"
    for piece in _split_words(body, s.chunk_words, s.chunk_overlap_words):
        chunks.append(Chunk(content=f"{header}\n\n{piece}", chunk_index=len(chunks)))

    for att in mail.attachments:
        if not att.text.strip():
            continue
        att_header = _header(mail, att.filename)
        for piece in _split_words(att.text, s.chunk_words, s.chunk_overlap_words):
            chunks.append(
                Chunk(content=f"{att_header}\n\n{piece}", chunk_index=len(chunks), attachment_filename=att.filename)
            )
    return chunks
