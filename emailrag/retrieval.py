"""Hybrid retrieval: filters → (vector ∪ keyword) → RRF fusion → rerank.

Why hybrid?
    Dense vectors capture meaning ("budget" ≈ "spend", "forecast") but are
    weak on exact tokens – names, codes, "Q4", ticket numbers. Postgres
    full-text search is the opposite. Reciprocal Rank Fusion (RRF) merges the
    two ranked lists without needing their scores to be comparable.

Why rerank?
    Bi-encoder retrieval scores query and passage independently. A
    cross-encoder reads them *together*, which is much more precise but too
    slow for the whole corpus – so it only re-scores the fused top-N.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from . import db, embeddings, llm, query_rules
from .config import get_settings
from .metrics import Timings
from .models import RetrievedChunk

log = logging.getLogger(__name__)

MAX_CHUNKS_PER_EMAIL = 2  # keep the context diverse


@dataclass
class RetrievalResult:
    chunks: list[RetrievedChunk]  # context for the LLM, in the order it sees them
    analysis: llm.QueryAnalysis
    filters: db.SearchFilters
    notes: list[str] = field(default_factory=list)
    ranked: list[RetrievedChunk] = field(default_factory=list)  # same chunks, relevance order


def rrf_fuse(rankings: list[list[RetrievedChunk]], k: int) -> list[RetrievedChunk]:
    """Reciprocal Rank Fusion: score(d) = Σ 1 / (k + rank_i(d))."""
    scores: dict[int, float] = {}
    by_id: dict[int, RetrievedChunk] = {}
    for ranking in rankings:
        for rank, chunk in enumerate(ranking, start=1):
            scores[chunk.chunk_id] = scores.get(chunk.chunk_id, 0.0) + 1.0 / (k + rank)
            by_id.setdefault(chunk.chunk_id, chunk)
    fused = sorted(by_id.values(), key=lambda c: scores[c.chunk_id], reverse=True)
    for c in fused:
        c.score = scores[c.chunk_id]
    return fused


def _resolve_filters(conn, user_id: str, analysis: llm.QueryAnalysis, notes: list[str]) -> db.SearchFilters:
    """Turn the analysis into filters, relaxing a sender filter that matches nothing.

    The analyser might extract "marketing" as a sender while the emails come
    from individual people – a hard filter would then return nothing, so we
    fall back to letting hybrid search find them by content instead.
    """
    filters = db.SearchFilters(analysis.sender, analysis.date_from, analysis.date_to)
    if filters.sender and db.count_matching_emails(conn, user_id, db.SearchFilters(filters.sender)) == 0:
        notes.append(f"no emails from '{filters.sender}' – sender filter relaxed")
        filters.sender = None
    return filters


def _diversify(chunks: list[RetrievedChunk], limit: int) -> list[RetrievedChunk]:
    picked, per_email = [], {}
    for c in chunks:
        if per_email.get(c.email_id, 0) >= MAX_CHUNKS_PER_EMAIL:
            continue
        per_email[c.email_id] = per_email.get(c.email_id, 0) + 1
        picked.append(c)
        if len(picked) == limit:
            break
    return picked


def analyze(question: str, user_id: str, mode: str | None = None) -> llm.QueryAnalysis:
    """Run the configured query analyser ("rules" or "llm")."""
    mode = mode or get_settings().query_analysis_mode
    if mode == "llm":
        return llm.analyze_query(question)
    return query_rules.analyze_query(question, user_id)


def retrieve(
    user_id: str,
    question: str,
    timings: Timings,
    mode: str = "hybrid",
    use_reranker: bool | None = None,
    use_analysis: bool | None = None,
    analysis: llm.QueryAnalysis | None = None,
) -> RetrievalResult:
    """Return the context chunks for ``question``.

    ``mode``: ``vector`` | ``keyword`` | ``hybrid`` (used by the evaluation to
    compare strategies). ``analysis`` lets a caller reuse a precomputed query
    analysis (the evaluation runs several modes per question).
    """
    s = get_settings()
    use_reranker = s.use_reranker if use_reranker is None else use_reranker
    use_analysis = s.use_query_analysis if use_analysis is None else use_analysis
    notes: list[str] = []

    if analysis is not None:
        pass
    elif use_analysis:
        with timings.track("query_analysis"):
            analysis = analyze(question, user_id)
    else:
        analysis = llm.QueryAnalysis(search_query=question)

    with timings.track("embed_query"):
        qvec = embeddings.embed_query(question)

    with db.connect(user_id) as conn:
        with timings.track("retrieval"):
            filters = _resolve_filters(conn, user_id, analysis, notes)
            # Sender is a hard filter; dates are a *soft* one. A date in the
            # question often describes the topic, not when the email was sent
            # ("results of the October webinar" arrive in November), so
            # in-window results get an extra ranking in the fusion (a boost)
            # instead of everything else being excluded.
            base = db.SearchFilters(sender=filters.sender)
            variants = [base]
            if filters.date_from or filters.date_to:
                variants.append(filters)
            n = s.candidates_per_retriever
            kw_text = f"{analysis.search_query} {analysis.sender or ''}".strip()
            rankings = []
            for f in variants:
                if mode in ("vector", "hybrid"):
                    rankings.append(db.vector_search(conn, user_id, qvec, f, n))
                if mode in ("keyword", "hybrid"):
                    rankings.append(db.keyword_search(conn, user_id, kw_text, f, n))
            candidates = rrf_fuse(rankings, s.rrf_k)

    want = s.context_chunks * (2 if analysis.intent == "summary" else 1)

    if use_reranker and candidates:
        with timings.track("rerank"):
            pool = candidates[: s.rerank_candidates]
            scores = embeddings.rerank(question, [c.content for c in pool])
            for c, sc in zip(pool, scores, strict=True):
                c.score = sc
            candidates = sorted(pool, key=lambda c: c.score, reverse=True)
            if s.rerank_margin > 0 and analysis.intent != "summary" and candidates:
                floor = candidates[0].score - s.rerank_margin
                kept = [c for c in candidates if c.score >= floor]
                candidates = kept if len(kept) >= s.min_context_chunks else candidates[: s.min_context_chunks]

    ranked = _diversify(candidates, want)
    chunks = list(ranked)
    if analysis.intent in ("latest", "summary"):
        # Relevance picked *which* emails; time decides the order the LLM sees.
        chunks.sort(key=lambda c: c.sent_at, reverse=analysis.intent == "latest")
    return RetrievalResult(chunks=chunks, analysis=analysis, filters=filters, notes=notes, ranked=ranked)
