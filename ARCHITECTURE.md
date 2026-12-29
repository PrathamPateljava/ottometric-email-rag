# Architecture

A local Retrieval-Augmented Generation (RAG) system over email. Every component is open source and
runs on one laptop (development machine: 16 GB Apple M4 MacBook Air). No email content is sent to a
hosted model API. Measurements, challenges and limitations are in **[EVALUATION.md](EVALUATION.md)**.

```
                ┌──────────────────────── ingest ────────────────────────┐
 .eml / .mbox ─┐│  parse MIME → strip quoted replies → extract attachment │
 Gmail API ────┴▶  text (PDF/DOCX/…) → header-prefixed chunks → embed     │──▶ Postgres + pgvector
                └─────────────────────────────────────────────────────────┘    emails / attachments /
                                                                               chunks (vector, tsvector)
                ┌───────────────────────── ask ──────────────────────────┐        ▲  row-level security:
 Bearer token ─▶│ 0 token → user_id (hashed lookup)                       │        │  role emailrag_app,
 question ─────▶│ 1 query analysis (rules) → {sender, dates, intent}      │        │  app.user_id = <user>
                │ 2 embed query                                           │        │
                │ 3 vector search (HNSW) ┐                                │────────┘
                │   full-text search     ┴▶ RRF fusion                    │
                │ 4 cross-encoder rerank → top 6, ≤2 chunks per email     │
                │ 5 local LLM answer (streamed) with [n] citations → links│
                └─────────────────────────────────────────────────────────┘
```

## 1. System design and component choices

| Layer | Choice | Why |
|---|---|---|
| Ingestion | Python `email` parser; `pypdf`, `python-docx` | Any RFC 5322 source works: `.eml`, `.mbox` (Gmail Takeout, Thunderbird, Apple Mail) and the Gmail API (raw RFC 822, read-only OAuth). |
| Chunking | ~300 words, 50 overlap, `Subject/From/Date` header on every chunk | Most emails fit in one chunk. The header means a fragment like "approved with changes" still carries who said it and when. |
| Embeddings | Qwen3-Embedding-0.6B | See §2 |
| Vector DB | PostgreSQL 17 + pgvector 0.8.1 | See §4 |
| Retrieval | Vector + full-text, Reciprocal Rank Fusion, cross-encoder rerank | Vectors capture meaning but blur exact tokens ("Q4", "PayFlow", "v3"); full-text is the reverse. RRF (`Σ 1/(60+rank)`) merges them without score calibration. |
| Reranker | ms-marco-MiniLM-L12-v2 | Same retrieval quality as bge-reranker-base and bge-reranker-v2-m3 on our data, at 0.2 s instead of 0.8 s or 7.3 s on CPU. |
| Query analysis | Rules (default), LLM optional | About 1 ms and deterministic. A sender only matches if it is one of the user's *real* senders next to a cue ("from X", "X said"). |
| LLM | Qwen3.5-4B, Q4_K_M, via Ollama | See §3 |
| Interfaces | `emailrag` CLI (Typer) and FastAPI with bearer tokens | |
| Framework | None (plain Python) | The pipeline is small; writing it directly keeps every step visible, timed and testable, and keeps isolation in our hands. |

**Query handling.** Similarity alone can't answer "When did I **last** hear from the marketing team?",
so the question is first turned into `{sender, date_from, date_to, intent}`:
- **sender** is a hard filter, dropped if it matches nothing;
- **dates** are a soft boost (an extra ranking in the fusion), because "results of the October
  webinar" were sent on November 3 and a hard filter removed them;
- **intent** (`lookup | latest | summary`) re-orders the final context by date. Relevance decides
  which emails are included; time decides the order the LLM reads them in.

**Verifiable answers.** The context is numbered `[1]..[6]` with full headers. The prompt requires
citations and an explicit "not found" when the context doesn't contain the answer. Every `[n]` maps to
a link: `file://…/message.eml` for local data, or `https://mail.google.com/mail/u/0/#all/<id>` for Gmail.

## 2. Embedding model: Qwen3-Embedding-0.6B

- **Quality for size:** at the time of selection it was the top open model under 1B parameters on MTEB retrieval.
- **Instruction-aware:** queries get a retrieval prompt and documents don't, which suits short
  questions searched against long emails.
- **Practical:** 1024 dimensions, 32K context (we cap at 1024 tokens per chunk), Apache-2.0.
- **Runs on CPU in fp32.** With Ollama holding the LLM on the GPU, running the embedder on Apple's
  MPS pushed the 16 GB machine into swap (query embedding 54 ms → 14 s). On CPU a query embeds in ~80 ms.
- **Considered:** bge-small-en-v1.5 (faster, weaker), EmbeddingGemma-300M, BGE-M3 (larger, slower).

## 3. LLM and quantization

- **Model: Qwen3.5-4B** (default), **Qwen3.5-9B** optional (`EMAILRAG_LLM_MODEL=qwen3.5:9b`).
  Generation on a laptop is limited by memory bandwidth: the 9B decodes at about 17 tokens/s, so the 4B
  is about 2.3x faster end to end. On the 18 evaluation questions the two agreed on 16. Strong
  instruction following and citation behaviour for its size; Mistral 7B (2023) was weaker at both.
- **Thinking mode off:** it roughly tripled latency with no visible gain on grounded QA.
- **Quantization: 4-bit K-quant (Q4_K_M).** 3.3 GB resident for the 4B (6.3 GB for the 9B). 8-bit would
  not leave room for Postgres and the embedding and rerank models in 16 GB. Q4_K_M is the usual
  quality/size sweet spot, and grounded QA (copying facts from context) is tolerant of it.
- **Runtime: Ollama** (llama.cpp with Metal): GPU acceleration, JSON-schema constrained output for the
  optional LLM query analyser, and one-line model swaps. Context window 8192 tokens, answers capped at
  400 tokens, streamed.

## 4. Vector database: PostgreSQL + pgvector

One database holds vectors, metadata, full-text search and access control. Plain SQL keeps filtering
and isolation explicit and auditable; Chroma, Qdrant or FAISS would need a second system for at least one of these.

| Setting | Value | Reason |
|---|---|---|
| Vector column | `chunks.embedding vector(1024)` | Matches the embedder |
| Index | HNSW, cosine, `m=16`, `ef_construction=64` | No training step (works from the first insert); better recall per ms than IVFFlat |
| Query-time | `hnsw.ef_search=100`, `hnsw.iterative_scan=relaxed_order` | Every search filters by user; pgvector 0.8's iterative scan keeps filtered results complete |
| Full-text | generated `tsvector` + GIN index | Keyword half of hybrid search; terms are OR-ed |
| Other | B-tree on `(user_id, sent_at)` | Sender/date filters and "latest" ordering |

Ingestion is idempotent: messages already stored are skipped, keyed on `(user_id, message_id)`.

## 5. Multi-user implementation

**Shared tables + Postgres row-level security (RLS)** rather than a schema or collection per user.
It keeps one set of tables and one HNSW index, and adding a user is one `INSERT`. Isolation is
enforced by the database, not by remembering a `WHERE` clause. Each layer below would stop a leak on its own:

1. **Identity comes from the token only.** `Authorization: Bearer <token>` → `user_id`; no endpoint
   accepts a user id from the client. Tokens are 256-bit random values; only their SHA-256 is stored.
2. **Restricted database role.** Requests run as `emailrag_app`: not a superuser, `NOBYPASSRLS`,
   doesn't own the tables, can't read `users`. It checks tokens only through a `SECURITY DEFINER` function.
3. **RLS policies.** `emails`, `attachments`, `chunks` and `query_log` have `ENABLE` + `FORCE ROW LEVEL
   SECURITY` with `USING / WITH CHECK (user_id = current_setting('app.user_id'))`. Each connection sets
   `app.user_id`; if it's missing, nothing is visible (fails closed).
4. **App-level filters.** SQL still includes `WHERE user_id = %s`, which also lets the planner use indexes.

Another user's email returns **404**, indistinguishable from an id that doesn't exist; missing or
forged tokens return **401**. This is covered by 14 tests against the real database
([tests/test_isolation.py](tests/test_isolation.py)), including a nearest-neighbour query with the
*other user's exact embedding*, and shown live by [scripts/demo_multiuser.sh](scripts/demo_multiuser.sh).

**Limits:** RLS trusts the `app.user_id` a connection sets (all SQL is parameterised and user ids are
pattern-validated); local Postgres uses `trust` auth; tokens don't expire (re-running `users create` rotates one).
