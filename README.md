# emailrag: a local, private RAG over your email

Ask questions about your inbox in plain English and get answers with citations, without your
email leaving your machine. No calls to OpenAI, Anthropic or any other hosted model.

```
$ emailrag ask alex "What did Sarah say about the Q4 budget?"
╭──────────────── What did Sarah say about the Q4 budget? ────────────────╮
│ Sarah Chen finalized the Q4 budget on October 2, 2026: $1.2M in total,   │
│ Product $300K, Engineering $490K, Marketing $410K [3][4]. ...            │
╰──────────────────────────────────────────────────────────────────────────╯
 #  Date        From        Subject                                   Link
 1  2026-09-15  Sarah Chen  Q4 budget planning kickoff               file:///…/002-budget-1.eml
 ...
```

| Component | Choice |
|---|---|
| LLM | **Qwen3.5-4B** (Q4_K_M) served by **Ollama**; 9B optional for more careful answers |
| Query analysis | rule-based sender, date and intent extraction (~1 ms); LLM optional |
| Embeddings | **Qwen3-Embedding-0.6B** (HuggingFace, sentence-transformers) |
| Reranker | cross-encoder (see [ARCHITECTURE.md](ARCHITECTURE.md) for the comparison) |
| Vector DB | **PostgreSQL 17 + pgvector 0.8** (HNSW) and Postgres full-text search |
| Sources | `.eml` / `.mbox` files, or **Gmail** via a read-only OAuth connector |
| Attachments | PDF, DOCX, TXT/CSV/HTML are extracted and indexed |

| Deliverable | File |
|---|---|
| Architecture (design, model choices, vector DB, multi-user) | **[ARCHITECTURE.md](ARCHITECTURE.md)** |
| Demo script (setup → ingest → queries → user isolation) | **[DEMO.md](DEMO.md)**, or run `scripts/demo.sh` |
| Evaluation report (benchmarks, challenges, limitations) | **[EVALUATION.md](EVALUATION.md)** (raw output: [reports/evaluation.md](reports/evaluation.md)) |
| Synthetic dataset | `data/emails/` (regenerate with `scripts/generate_synthetic.py`) |

---

## 1. Setup (macOS / Apple Silicon; Linux works the same with apt)

Requirements: Python 3.11+, PostgreSQL 17 with pgvector, Ollama, and about 10 GB of disk for models.

```bash
# PostgreSQL + pgvector
brew install postgresql@17 && brew services start postgresql@17
# Homebrew's pgvector bottle targets PG 18+, so build it for PG 17:
cd /tmp && git clone --branch v0.8.1 --depth 1 https://github.com/pgvector/pgvector.git && cd pgvector \
  && make PG_CONFIG=/opt/homebrew/opt/postgresql@17/bin/pg_config \
  && make install PG_CONFIG=/opt/homebrew/opt/postgresql@17/bin/pg_config
createdb emailrag

# LLM
brew install ollama && brew services start ollama
ollama pull qwen3.5:4b          # default answer model
ollama pull qwen3.5:9b          # optional: slower, more careful (EMAILRAG_LLM_MODEL=qwen3.5:9b)

# Python
cd <this repo>
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt && pip install -e .
```

The HuggingFace embedding and reranker models download automatically on first use (about 1.5 GB).
After that, everything runs offline.

All settings live in [`emailrag/config.py`](emailrag/config.py). Override any of them with an
`EMAILRAG_*` environment variable or a `.env` file, e.g. `EMAILRAG_LLM_MODEL=mistral`.

## 2. Demo script

Run everything below in one go with `scripts/demo.sh`; [DEMO.md](DEMO.md) explains each step.

```bash
# 1. Create the schema (tables, indexes, row-level security, restricted app role)
emailrag init

# 2. Generate the synthetic dataset (two mailboxes, with PDF/DOCX attachments)
python scripts/generate_synthetic.py

# 3. Create users (each prints an API token once) and ingest their sample emails
emailrag users create alex   --name "Alex Rivera"
emailrag users create jordan --name "Jordan Blake"
emailrag ingest alex   data/emails/alex
emailrag ingest jordan data/emails/jordan
emailrag stats

# 4. Run the example queries
emailrag ask alex "What did Sarah say about the Q4 budget?"
emailrag ask alex "Show me emails discussing the API integration project"
emailrag ask alex "When did I last hear from the marketing team?"
emailrag ask alex "Summarize all conversations about the product launch"

# 5. Check a cited source: open the file:// link, or
emailrag show alex <email id>

# 6. Interactive mode (models stay loaded, so it's faster after the first question)
emailrag chat alex

# 7. Benchmarks + retrieval-quality evaluation → reports/evaluation.md
python scripts/evaluate.py --generate
```

Useful flags for comparing strategies: `--mode vector|keyword|hybrid`, `--no-rerank`, `--no-analysis`.

### Multi-user: switch between users and demonstrate isolation

Each user has their own mailbox, and Postgres row-level security makes other users' rows invisible.
The HTTP API identifies the user from the bearer token only.

```bash
# Save the tokens printed by `emailrag users create` (the file is git-ignored):
#   secrets/demo_tokens.env  →  ALEX_TOKEN=erag_...  and  JORDAN_TOKEN=erag_...
scripts/demo_multiuser.sh      # starts the API on :8791 and runs the checks below
```

What the demo shows:
1. Both users ask *"What did Sarah say about the Q4 budget?"*. Alex gets Sarah **Chen** ($1.2M, Northwind);
   Jordan gets Sarah **Lopez** ($2.8M, Bluepeak). Each sees only their own Sarah.
2. Jordan asks about Alex's private PayFlow project and gets no PayFlow information.
3. Alex requests one of Jordan's emails by id and gets **404**.
4. Missing or forged tokens get **401**.
5. In raw SQL, the app's database role with no user set sees **0 rows**.

Using the API directly (`emailrag serve`, then open http://127.0.0.1:8791/docs):

```bash
curl -s -X POST http://127.0.0.1:8791/ask -H "Authorization: Bearer $ALEX_TOKEN" \
  -H 'Content-Type: application/json' -d '{"question": "When did I last hear from the marketing team?"}'
curl -s -N -X POST http://127.0.0.1:8791/ask/stream -H "Authorization: Bearer $ALEX_TOKEN" \
  -H 'Content-Type: application/json' -d '{"question": "Why was the launch moved?"}'     # streamed NDJSON
curl -s -X POST http://127.0.0.1:8791/ingest -H "Authorization: Bearer $ALEX_TOKEN" -F files=@some.eml
```

Isolation tests: `pytest tests/test_isolation.py`. The design is in
[ARCHITECTURE.md → Multi-user isolation](ARCHITECTURE.md#multi-user-isolation).

## 3. Using your own Gmail

1. In Google Cloud Console, create a project and enable the **Gmail API**.
2. On the OAuth consent screen, choose *External* and add your address as a test user.
3. Under Credentials, create an **OAuth client ID** of type *Desktop app* and save it as `secrets/credentials.json`.
4. Run:

```bash
emailrag users create me --name "Your Name"
emailrag gmail me --query "newer_than:90d" --max-messages 300
emailrag ask me "When did I last hear from the marketing team?"
```

Only the `gmail.readonly` scope is requested. The token is cached in `secrets/` (git-ignored).
Gmail is used only as the data source; parsing, embedding, storage and generation all run locally.
Cited sources link straight to the message in Gmail.

## 4. Project layout

```
emailrag/
  config.py        settings (env-overridable)
  ingest/          .eml/.mbox parsing, attachment text extraction, Gmail connector
  chunking.py      header-prefixed, paragraph-aware chunks
  embeddings.py    embedding model + cross-encoder reranker (local)
  db.py            Postgres/pgvector schema, RLS + app role, users/tokens, vector + full-text search
  query_rules.py   rule-based query analysis (sender, dates, intent)
  retrieval.py     query filters → hybrid search → RRF → rerank
  llm.py           Ollama: cited, streamed answers (+ optional LLM query analysis)
  pipeline.py      ingest() and ask()
  api.py           FastAPI server, bearer-token auth
  cli.py           `emailrag` command
scripts/
  generate_synthetic.py   synthetic mailboxes (alex, jordan)
  evaluate.py             retrieval quality + latency report
  demo.sh                 end-to-end demo (setup checks → ingest → queries → isolation)
  demo_multiuser.sh       isolation demo over HTTP
eval/questions.json       labelled evaluation questions
tests/                    unit tests + isolation tests against Postgres (pytest)
```

## 5. Tests

```bash
pytest
```
