"""HTTP API: each request acts as the user who owns the bearer token.

    POST /ask            {"question": "..."}             → answer + cited sources (JSON)
    POST /ask/stream     {"question": "..."}             → NDJSON: tokens as they are generated
    GET  /emails/{id}                                    → one of *your* emails (404 otherwise)
    POST /ingest         multipart .eml / .mbox files    → ingest into *your* mailbox
    GET  /me                                             → who the token belongs to, index stats

Security model
--------------
* The user is taken **only** from ``Authorization: Bearer <token>``; no
  endpoint accepts a ``user_id`` parameter, so a client cannot ask for
  someone else's data.
* Tokens are random 256-bit values; the database stores only their SHA-256.
* Every database access runs as the restricted ``emailrag_app`` role with
  ``app.user_id`` set, so Postgres row-level security filters every query.
  A request for another user's email id returns 404, exactly as if it did
  not exist, which doesn't reveal that the id exists.

Run with ``emailrag serve`` (binds to 127.0.0.1 by default).
"""

from __future__ import annotations

import json
import logging
import tempfile
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, File, HTTPException, UploadFile, status
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from . import db, embeddings, llm
from .config import get_settings
from .ingest import iter_emails
from .metrics import Timings
from .models import RetrievedChunk
from .pipeline import ask, ingest
from .retrieval import retrieve

log = logging.getLogger(__name__)

MAX_UPLOAD_BYTES = 50 * 1024 * 1024


@asynccontextmanager
async def lifespan(_: FastAPI):
    # Load models once at startup so the first request isn't slow.
    embeddings.warm_up(get_settings().use_reranker)
    yield


app = FastAPI(title="emailrag", version="0.2.0", lifespan=lifespan)
_bearer = HTTPBearer(auto_error=False)


def current_user(creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]) -> str:
    user_id = db.authenticate(creds.credentials) if creds else None
    if not user_id:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "invalid or missing API token", headers={"WWW-Authenticate": "Bearer"}
        )
    return user_id


User = Annotated[str, Depends(current_user)]


# ------------------------------------------------------------------ schemas


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    mode: str = Field("hybrid", pattern="^(vector|keyword|hybrid)$")
    rerank: bool | None = None


class Source(BaseModel):
    n: int
    email_id: int
    date: str
    sender: str
    subject: str
    attachment: str | None
    link: str | None  # original (Gmail URL or file:// path)
    api_url: str  # this API's view of the email


class AskResponse(BaseModel):
    question: str
    answer: str
    sources: list[Source]
    timings_ms: dict[str, float]


def _sources(chunks: list[RetrievedChunk]) -> list[Source]:
    return [
        Source(
            n=i, email_id=c.email_id, date=c.sent_at.isoformat(), sender=f"{c.sender_name} <{c.sender_email}>",
            subject=c.subject, attachment=c.attachment_filename, link=c.link, api_url=f"/emails/{c.email_id}",
        )
        for i, c in enumerate(chunks, start=1)
    ]


# ------------------------------------------------------------------ routes


@app.get("/me")
def me(user: User) -> dict:
    row = (db.stats(user) or [{}])[0]
    return {"user_id": user, "emails": row.get("emails", 0), "chunks": row.get("chunks", 0)}


@app.post("/ask", response_model=AskResponse)
def ask_endpoint(req: AskRequest, user: User) -> AskResponse:
    a = ask(user, req.question, mode=req.mode, use_reranker=req.rerank)
    return AskResponse(question=a.question, answer=a.answer, sources=_sources(a.sources), timings_ms=a.timings.as_dict())


@app.post("/ask/stream")
def ask_stream(req: AskRequest, user: User) -> StreamingResponse:
    """Newline-delimited JSON: ``{"sources": [...]}``, then ``{"token": "..."}`` lines, then ``{"done": ...}``."""

    def events():
        timings = Timings()
        started = time.perf_counter()
        result = retrieve(user, req.question, timings, mode=req.mode, use_reranker=req.rerank)
        yield json.dumps({"sources": [s.model_dump() for s in _sources(result.chunks)]}) + "\n"
        with timings.track("generation"):
            for i, tok in enumerate(llm.stream_answer(req.question, result.chunks, result.analysis.intent)):
                if i == 0:
                    timings.mark("time_to_first_token", (time.perf_counter() - started) * 1000)
                yield json.dumps({"token": tok}) + "\n"
        yield json.dumps({"done": True, "timings_ms": timings.as_dict()}) + "\n"

    return StreamingResponse(events(), media_type="application/x-ndjson")


@app.get("/emails/{email_id}")
def get_email(email_id: int, user: User) -> dict:
    row = db.get_email(user, email_id)
    if row is None:
        # Same response whether the id doesn't exist or belongs to someone else.
        raise HTTPException(status.HTTP_404_NOT_FOUND, "email not found")
    return {
        "id": row["id"], "subject": row["subject"], "from": f"{row['sender_name']} <{row['sender_email']}>",
        "to": row["recipients"], "date": row["sent_at"].isoformat(), "body": row["body"],
        "attachments": [a["filename"] for a in row["attachments"]], "link": row["link"],
    }


@app.post("/ingest")
def ingest_files(user: User, files: Annotated[list[UploadFile], File(description=".eml or .mbox files")]) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        for f in files:
            name = Path(f.filename or "upload.eml").name
            if Path(name).suffix.lower() not in {".eml", ".mbox"}:
                raise HTTPException(status.HTTP_400_BAD_REQUEST, f"{name}: only .eml and .mbox are supported")
            data = f.file.read(MAX_UPLOAD_BYTES + 1)
            if len(data) > MAX_UPLOAD_BYTES:
                raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, f"{name} is larger than 50 MB")
            (Path(tmp) / name).write_bytes(data)
        def without_temp_links():
            # Links to the temp files would be dead; uploaded mail is referenced via /emails/{id}.
            for mail in iter_emails(Path(tmp)):
                mail.link = None
                yield mail

        report = ingest(user, without_temp_links())
    return {"emails_seen": report.emails_seen, "emails_new": report.emails_new,
            "attachments": report.attachments, "chunks": report.chunks,
            "embedding_s": round(report.embed_s, 2)}
