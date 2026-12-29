# Demo script

Step-by-step commands to set up the environment, ingest sample emails, run the example queries and
(bonus) switch between users to demonstrate isolation.

**One command does all of it:**

```bash
scripts/demo.sh
```

It is safe to re-run (existing data is kept; already-ingested emails are skipped).
`scripts/demo.sh --fresh` wipes the database first and asks before doing so.
The steps below are what the script runs, so you can also go through them by hand.

---

## 1. Set up the environment (once)

macOS / Apple Silicon shown; on Linux use your package manager for Postgres and Ollama.

```bash
# PostgreSQL 17 + pgvector
brew install postgresql@17 && brew services start postgresql@17
# Homebrew's pgvector bottle targets PG 18+, so build pgvector for PG 17:
(cd /tmp && git clone --branch v0.8.1 --depth 1 https://github.com/pgvector/pgvector.git && cd pgvector \
  && make PG_CONFIG=/opt/homebrew/opt/postgresql@17/bin/pg_config \
  && make install PG_CONFIG=/opt/homebrew/opt/postgresql@17/bin/pg_config)
createdb emailrag

# Local LLM
brew install ollama && brew services start ollama
ollama pull qwen3.5:4b

# Python environment (from the project folder)
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt && pip install -e .
```

The embedding model and reranker download from Hugging Face on first use (about 1.5 GB) and then run offline.

## 2. Create the schema

```bash
emailrag init
```

Creates the tables, the HNSW vector index and full-text index, the row-level security policies and
the restricted `emailrag_app` database role.

## 3. Ingest sample emails

```bash
python scripts/generate_synthetic.py                 # data/emails/alex (32) and data/emails/jordan (9), with PDF/DOCX attachments

emailrag users create alex   --name "Alex Rivera"    # prints an API token once: save it
emailrag users create jordan --name "Jordan Blake"

emailrag ingest alex   data/emails/alex
emailrag ingest jordan data/emails/jordan
emailrag stats                                       # emails / attachments / chunks per user
```

Each `ingest` prints a report: emails seen and new, attachments, chunks embedded, and time per stage.

## 4. Run example queries

```bash
emailrag ask alex "What did Sarah say about the Q4 budget?"
emailrag ask alex "Show me emails discussing the API integration project"
emailrag ask alex "When did I last hear from the marketing team?"
emailrag ask alex "Summarize all conversations about the product launch"
```

Each answer streams in, followed by a **sources table**: every `[n]` citation maps to an email with
its date, sender, subject and a link (`file://` for local files, `mail.google.com` for Gmail).
A `timings (ms)` line shows each stage.

```bash
emailrag show alex <email id>      # open a cited email, with its attachments
emailrag chat alex                 # interactive; models stay loaded, so answers are faster
```

Compare retrieval strategies on any question with `--mode vector|keyword|hybrid`, `--no-rerank` or `--no-analysis`.

## 5. (Bonus) Switch between users and demonstrate isolation

Put the two tokens from step 3 in `secrets/demo_tokens.env` (git-ignored; `scripts/demo.sh` does this for you):

```
ALEX_TOKEN=erag_...
JORDAN_TOKEN=erag_...
```

Then:

```bash
scripts/demo_multiuser.sh
```

It starts the HTTP API on port 8791 and shows:

| Check | Expected |
|---|---|
| Both users ask *"What did Sarah say about the Q4 budget?"* | Alex gets Sarah **Chen**, $1.2M; Jordan gets Sarah **Lopez**, $2.8M |
| Jordan asks about Alex's private PayFlow project | No PayFlow information |
| Alex requests one of Jordan's email ids | **404**, as if it didn't exist |
| No token / forged token | **401** |
| Database app role with no user set | **0 rows** visible |

The same on the command line, as each user:

```bash
emailrag ask alex   "What did Sarah say about the Q4 budget?"
emailrag ask jordan "What did Sarah say about the Q4 budget?"
```

## 6. Optional: your own Gmail

See README §3 for the one-time Google Cloud setup (read-only OAuth client saved as `secrets/credentials.json`), then:

```bash
emailrag users create me --name "Your Name"
emailrag gmail me --query "newer_than:90d" --max-messages 300
emailrag chat me
```

## 7. Tests and evaluation

```bash
pytest                                   # 28 tests: parsing/chunking + isolation against Postgres
python scripts/evaluate.py --generate    # retrieval quality + latency → reports/evaluation.md
```
