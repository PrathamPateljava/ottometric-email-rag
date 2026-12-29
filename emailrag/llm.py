"""Talking to the local LLM through Ollama.

Two jobs:
1. :func:`analyze_query` – turn a question into structured search filters
   (sender, date range, intent) using Ollama's JSON-schema constrained output.
2. :func:`generate_answer` – answer from retrieved email context with
   numbered citations that map back to clickable links.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime, timezone
from functools import lru_cache

import ollama

from .config import get_settings
from .models import RetrievedChunk

log = logging.getLogger(__name__)


@lru_cache
def _client() -> ollama.Client:
    return ollama.Client(host=get_settings().ollama_host)


def _chat_kwargs(messages: list[dict], model: str | None, fmt: dict | None, num_predict: int | None) -> dict:
    s = get_settings()
    options = {"temperature": s.llm_temperature, "num_ctx": s.llm_num_ctx}
    if num_predict:
        options["num_predict"] = num_predict
    return dict(model=model or s.llm_model, messages=messages, options=options, format=fmt, keep_alive="30m")


def _call(stream: bool, kwargs: dict):
    """Thinking is disabled: for grounded QA over a handful of emails it
    roughly triples latency without a measurable gain in answer quality."""
    try:
        return _client().chat(think=False, stream=stream, **kwargs)
    except ollama.ResponseError as exc:
        if "think" not in str(exc).lower():
            raise
        return _client().chat(stream=stream, **kwargs)  # model without a thinking toggle (e.g. mistral)


def _chat(messages: list[dict], fmt: dict | None = None, num_predict: int | None = None, model: str | None = None) -> str:
    resp = _call(False, _chat_kwargs(messages, model, fmt, num_predict))
    return resp.message.content or ""


def _chat_stream(messages: list[dict], num_predict: int | None = None, model: str | None = None) -> Iterator[str]:
    for part in _call(True, _chat_kwargs(messages, model, None, num_predict)):
        if part.message.content:
            yield part.message.content


# ------------------------------------------------------------ query analysis

INTENTS = ("lookup", "latest", "summary")

_ANALYSIS_SCHEMA = {
    "type": "object",
    "properties": {
        "sender": {"type": ["string", "null"]},
        "date_from": {"type": ["string", "null"]},
        "date_to": {"type": ["string", "null"]},
        "intent": {"type": "string", "enum": list(INTENTS)},
        "search_query": {"type": "string"},
    },
    "required": ["sender", "date_from", "date_to", "intent", "search_query"],
}

_ANALYSIS_PROMPT = """You convert a question about the user's email inbox into search parameters.
Today is {today}.

Return JSON with:
- sender: the person, team or organisation the emails are FROM if the question names one
  (e.g. "Sarah", "marketing"), else null. Use the shortest distinctive name
  ("marketing team" -> "marketing"). Do not put topics here.
- date_from / date_to: ISO dates (YYYY-MM-DD) only if the question states a time window
  ("last week", "in October", "since Monday"), else null. date_to is exclusive.
- intent: "latest" if the question asks when something last/most recently happened;
  "summary" ONLY if it explicitly asks to summarise / give an overview of / list all
  conversations; otherwise "lookup" (most questions are "lookup").
- search_query: the topic keywords to search for (no filler words such as
  "what did", "show me", "emails").

Reply with compact JSON on a single line.

Question: {question}"""


@dataclass
class QueryAnalysis:
    sender: str | None = None
    date_from: datetime | None = None
    date_to: datetime | None = None
    intent: str = "lookup"
    search_query: str = ""


def _parse_date(value) -> datetime | None:
    if not value:
        return None
    try:
        d = date.fromisoformat(str(value)[:10])
        return datetime(d.year, d.month, d.day, tzinfo=timezone.utc)
    except ValueError:
        return None


def analyze_query(question: str, today: date | None = None) -> QueryAnalysis:
    s = get_settings()
    today = today or date.today()
    prompt = _ANALYSIS_PROMPT.format(today=today.isoformat(), question=question)
    try:
        raw = _chat(
            [{"role": "user", "content": prompt}],
            fmt=_ANALYSIS_SCHEMA,
            num_predict=120,
            model=s.analysis_model or s.llm_model,
        )
        data = json.loads(raw)
    except Exception as exc:  # analysis is an optimisation – never fail the query
        log.warning("Query analysis failed (%s); falling back to plain search", exc)
        return QueryAnalysis(search_query=question)
    sender = (data.get("sender") or "").strip() or None
    return QueryAnalysis(
        sender=sender,
        date_from=_parse_date(data.get("date_from")),
        date_to=_parse_date(data.get("date_to")),
        intent=data.get("intent") if data.get("intent") in INTENTS else "lookup",
        search_query=(data.get("search_query") or question).strip(),
    )


# ------------------------------------------------------------ answering

_SYSTEM_PROMPT = """You are an assistant that answers questions about the user's own emails.
Rules:
- Use ONLY the numbered emails provided. If they do not contain the answer, say so plainly.
- Cite every claim with the email number in square brackets, e.g. [2] or [1][3].
- Mention who said what and when (sender and date) when it matters.
- Be concise: a short paragraph or a few bullet points."""


def build_context(chunks: list[RetrievedChunk]) -> str:
    blocks = []
    for i, c in enumerate(chunks, start=1):
        # The chunk already starts with a subject/from/date header; replace it
        # with the full header (incl. recipients) to avoid repeating it.
        body = c.content.split("\n\n", 1)[-1]
        blocks.append(f"[{i}]\n{c.header()}\n\n{body}")
    return "\n\n---\n\n".join(blocks)


NO_RESULTS = "I couldn't find any emails related to that question."


def _answer_messages(question: str, chunks: list[RetrievedChunk], intent: str) -> list[dict]:
    hint = ""
    if intent == "latest":
        # Retrieval already sorted newest first, so say which one is newest
        # rather than relying on the model to compare dates (small models
        # sometimes pick the wrong one).
        newest = chunks[0].sent_at.strftime("%B %d, %Y")
        hint = (
            f"\nThe emails are ordered newest first. The most recent relevant email is [1], "
            f"sent {newest}; answer about that one first."
        )
    elif intent == "summary":
        hint = "\nSummarise across all the emails, in chronological order."
    return [
        {"role": "system", "content": _SYSTEM_PROMPT},
        {"role": "user", "content": f"Emails:\n\n{build_context(chunks)}\n\nQuestion: {question}{hint}"},
    ]


def stream_answer(question: str, chunks: list[RetrievedChunk], intent: str = "lookup") -> Iterator[str]:
    """Yield the answer token by token, so the first words appear in about a second."""
    if not chunks:
        yield NO_RESULTS
        return
    yield from _chat_stream(_answer_messages(question, chunks, intent), num_predict=get_settings().max_answer_tokens)


def generate_answer(question: str, chunks: list[RetrievedChunk], intent: str = "lookup") -> str:
    return "".join(stream_answer(question, chunks, intent)).strip()
