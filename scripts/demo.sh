#!/usr/bin/env bash
# End-to-end demo: check the environment, ingest the sample mailboxes, run the
# example queries, then switch users and demonstrate isolation.
#
# Usage:  scripts/demo.sh            # safe to re-run; keeps existing data
#         scripts/demo.sh --fresh    # drop ALL tables first (deletes every user's data)
#
# Step-by-step explanation: DEMO.md
set -euo pipefail
cd "$(dirname "$0")/.."

FRESH=0
[[ "${1:-}" == "--fresh" ]] && FRESH=1

step() { printf '\n\033[1;36m== %s ==\033[0m\n' "$*"; }
die()  { printf '\033[1;31m%s\033[0m\n' "$*" >&2; exit 1; }

# ---------------------------------------------------------------- 1. environment
step "1. Check the environment"
[[ -x .venv/bin/emailrag ]] || die "No .venv found. Follow README §1 (Setup) first."
# shellcheck disable=SC1091
source .venv/bin/activate
psql -d emailrag -Atc 'select 1' >/dev/null 2>&1 || die "Can't reach Postgres database 'emailrag' (brew services start postgresql@17; createdb emailrag)."
psql -d emailrag -Atc "select extversion from pg_extension where extname='vector'" | grep -q . \
  || psql -d emailrag -c 'create extension if not exists vector' >/dev/null \
  || die "pgvector is not installed for this Postgres (see README §1)."
curl -s -m 3 http://127.0.0.1:11434/api/tags >/dev/null || die "Ollama isn't running (open the Ollama app or run: ollama serve)."
MODEL=$(python -c 'from emailrag.config import get_settings; print(get_settings().llm_model)')
ollama list | awk '{print $1}' | grep -qx "$MODEL" || die "Model $MODEL not pulled (ollama pull $MODEL)."
echo "Python venv, Postgres + pgvector, Ollama ($MODEL): OK"
# Once the embedding + reranker models are cached, run fully offline (also silences HF Hub warnings).
HF_CACHE="${HF_HOME:-$HOME/.cache/huggingface}/hub"
if [[ -d "$HF_CACHE/models--Qwen--Qwen3-Embedding-0.6B" && -d "$HF_CACHE/models--cross-encoder--ms-marco-MiniLM-L12-v2" ]]; then
  export HF_HUB_OFFLINE=1
  echo "Hugging Face models cached: running offline"
fi

# ---------------------------------------------------------------- 2. schema
step "2. Create the schema (tables, HNSW + full-text indexes, row-level security, app role)"
if (( FRESH )); then
  read -r -p "--fresh deletes ALL users and emails in the database. Continue? [y/N] " ok
  [[ "$ok" == [yY] ]] || die "Aborted."
  emailrag init --reset
else
  emailrag init
fi

# ---------------------------------------------------------------- 3. data + users
step "3. Generate synthetic mailboxes and create two users"
[[ -d data/emails/alex && -d data/emails/jordan ]] || python scripts/generate_synthetic.py
echo "alex: $(ls data/emails/alex | wc -l | tr -d ' ') files · jordan: $(ls data/emails/jordan | wc -l | tr -d ' ') files"

TOKENS=secrets/demo_tokens.env
mkdir -p secrets && chmod 700 secrets
new_token() {  # create/rotate a user and return its token without printing it
  emailrag users create "$1" --name "$2" | grep -o 'erag_[A-Za-z0-9_-]*'
}
users_exist=$(psql -d emailrag -Atc "select count(*) from users where user_id in ('alex','jordan')")
if [[ ! -f "$TOKENS" || "$users_exist" != 2 ]]; then
  ALEX_TOKEN=$(new_token alex "Alex Rivera")
  JORDAN_TOKEN=$(new_token jordan "Jordan Blake")
  printf 'ALEX_TOKEN=%s\nJORDAN_TOKEN=%s\n' "$ALEX_TOKEN" "$JORDAN_TOKEN" > "$TOKENS"
  chmod 600 "$TOKENS"
  echo "Created users alex and jordan; API tokens saved to $TOKENS (not printed)."
else
  echo "Users alex and jordan already exist; reusing tokens in $TOKENS."
fi

# ---------------------------------------------------------------- 4. ingest
step "4. Ingest the sample emails (already-stored messages are skipped)"
emailrag ingest alex   data/emails/alex
emailrag ingest jordan data/emails/jordan
emailrag stats

# ---------------------------------------------------------------- 5. queries
step "5. Run the example queries (as alex)"
for q in \
  "What did Sarah say about the Q4 budget?" \
  "Show me emails discussing the API integration project" \
  "When did I last hear from the marketing team?" \
  "Summarize all conversations about the product launch"; do
  emailrag ask alex "$q"
done

# ---------------------------------------------------------------- 6. isolation
step "6. Switch between users and demonstrate isolation (HTTP API)"
scripts/demo_multiuser.sh

step "Done"
echo "Try it yourself:  emailrag chat alex   |   emailrag chat jordan"
