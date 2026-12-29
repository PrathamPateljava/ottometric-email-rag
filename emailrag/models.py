"""Plain data containers passed between pipeline stages."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class Attachment:
    filename: str
    content_type: str
    text: str  # extracted plain text ("" if the type is unsupported)


@dataclass
class Email:
    message_id: str  # RFC 5322 Message-ID (or Gmail id) – unique per user
    sender_name: str
    sender_email: str
    recipients: list[str]  # To + Cc addresses
    subject: str
    body: str  # main text, quoted replies stripped
    sent_at: datetime  # timezone-aware
    thread_id: str | None = None
    link: str | None = None  # where a human can open the original email
    source: str = "file"  # file | gmail
    attachments: list[Attachment] = field(default_factory=list)


@dataclass
class Chunk:
    """A piece of text that gets its own embedding."""

    content: str
    chunk_index: int
    attachment_filename: str | None = None


@dataclass
class RetrievedChunk:
    chunk_id: int
    email_id: int
    content: str
    subject: str
    sender_name: str
    sender_email: str
    recipients: list[str]
    sent_at: datetime
    link: str | None
    attachment_filename: str | None
    score: float = 0.0  # fused / reranked score

    def header(self) -> str:
        where = f" (attachment: {self.attachment_filename})" if self.attachment_filename else ""
        return (
            f"From: {self.sender_name} <{self.sender_email}>\n"
            f"To: {', '.join(self.recipients)}\n"
            f"Date: {self.sent_at:%Y-%m-%d %H:%M %Z}\n"
            f"Subject: {self.subject}{where}"
        )
