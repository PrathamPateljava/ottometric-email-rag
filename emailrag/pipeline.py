"""High-level operations: ingest a mailbox, ask a question."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from . import db, embeddings, llm, query_rules
from .chunking import chunk_email
from .config import get_settings
from .metrics import Timings
from .models import Email, RetrievedChunk
from .retrieval import retrieve

log = logging.getLogger(__name__)


# ------------------------------------------------------------------ ingest


@dataclass
class IngestReport:
    model_load_s: float = 0.0
    emails_seen: int = 0
    emails_new: int = 0
    attachments: int = 0
    chunks: int = 0
    parse_s: float = 0.0
    embed_s: float = 0.0
    store_s: float = 0.0

    @property
    def chunks_per_s(self) -> float:
        return self.chunks / self.embed_s if self.embed_s else 0.0


def ingest(user_id: str, emails: Iterable[Email], batch_size: int = 32) -> IngestReport:
    """Parse → chunk → embed → store. Idempotent: already-stored emails are skipped.

    Everything is written through a connection scoped to ``user_id``, so
    row-level security rejects any row that isn't this user's.
    """
    db.validate_user_id(user_id)
    report = IngestReport()
    pending: list[tuple[Email, list]] = []

    # Load the model up front so "embedding time" measures embedding only.
    t0 = time.perf_counter()
    embeddings.embed_documents(["warm up"])
    report.model_load_s = time.perf_counter() - t0

    def flush(conn) -> None:
        if not pending:
            return
        texts = [c.content for _, chunks in pending for c in chunks]
        t0 = time.perf_counter()
        vectors = embeddings.embed_documents(texts) if texts else []
        report.embed_s += time.perf_counter() - t0

        t0 = time.perf_counter()
        offset = 0
        for mail, chunks in pending:
            email_id = db.insert_email(conn, user_id, mail)
            if email_id is not None:
                db.insert_chunks(conn, user_id, email_id, chunks, vectors[offset : offset + len(chunks)])
                report.emails_new += 1
                report.chunks += len(chunks)
                report.attachments += len(mail.attachments)
            offset += len(chunks)
        conn.commit()
        report.store_s += time.perf_counter() - t0
        pending.clear()
        query_rules.clear_cache()  # new senders may have arrived

    with db.connect(user_id) as conn:
        existing = {
            r["message_id"]
            for r in conn.execute("SELECT message_id FROM emails WHERE user_id = %s", (user_id,))
        }
        iterator = iter(emails)
        while True:
            t0 = time.perf_counter()
            mail = next(iterator, None)
            report.parse_s += time.perf_counter() - t0
            if mail is None:
                break
            report.emails_seen += 1
            if mail.message_id in existing:
                continue
            existing.add(mail.message_id)
            pending.append((mail, chunk_email(mail)))
            if len(pending) >= batch_size:
                flush(conn)
        flush(conn)
    return report


# ------------------------------------------------------------------ ask


@dataclass
class Answer:
    question: str
    answer: str
    sources: list[RetrievedChunk]
    timings: Timings
    analysis: llm.QueryAnalysis | None = None
    notes: list[str] = field(default_factory=list)


def ask(
    user_id: str,
    question: str,
    generate: bool = True,
    on_token: Callable[[str], None] | None = None,
    **retrieval_kwargs,
) -> Answer:
    """Retrieve context and generate a cited answer.

    ``on_token`` receives the answer incrementally as it is generated
    (streaming). Timings record ``time_to_first_token`` measured from the
    moment the question was asked, which is the latency a user feels.
    """
    timings = Timings()
    started = time.perf_counter()
    result = retrieve(user_id, question, timings, **retrieval_kwargs)
    parts: list[str] = []
    if generate:
        with timings.track("generation"):
            for token in llm.stream_answer(question, result.chunks, result.analysis.intent):
                if not parts:
                    timings.mark("time_to_first_token", (time.perf_counter() - started) * 1000)
                parts.append(token)
                if on_token:
                    on_token(token)
        db.log_query(user_id, question, timings.as_dict(), len(result.chunks), get_settings().llm_model)
    return Answer(question, "".join(parts).strip(), result.chunks, timings, result.analysis, result.notes)
