#!/usr/bin/env bash
# Multi-user isolation demo over the HTTP API.
#
# Prereqs: `emailrag init`, both mailboxes ingested, and tokens created with
#   emailrag users create alex   → put it in secrets/demo_tokens.env as ALEX_TOKEN=...
#   emailrag users create jordan → JORDAN_TOKEN=...
#
# Usage: scripts/demo_multiuser.sh
set -euo pipefail
cd "$(dirname "$0")/.."

# shellcheck disable=SC1091
source secrets/demo_tokens.env
: "${ALEX_TOKEN:?missing in secrets/demo_tokens.env}" "${JORDAN_TOKEN:?missing in secrets/demo_tokens.env}"

PORT=${EMAILRAG_PORT:-8791}
API=http://127.0.0.1:$PORT
PY=.venv/bin/python
started_server=0

is_emailrag() { curl -s -m 3 "$API/openapi.json" 2>/dev/null | grep -q '"title":"emailrag"'; }

if ! is_emailrag; then
  if curl -s -m 3 -o /dev/null "$API/"; then
    echo "Port $PORT is used by another service; set EMAILRAG_PORT to a free port." >&2; exit 1
  fi
  echo "Starting API server on :$PORT (loads models, ~20 s)…"
  LOG=$(mktemp -t emailrag-demo-server)
  .venv/bin/emailrag serve --port "$PORT" >"$LOG" 2>&1 &
  SERVER_PID=$!
  started_server=1
  trap '[ "$started_server" = 1 ] && kill $SERVER_PID 2>/dev/null' EXIT
  for _ in $(seq 1 120); do is_emailrag && break; sleep 1; done
  is_emailrag || { echo "server failed to start, see $LOG" >&2; exit 1; }
fi

ask() {  # ask <token> <question>
  curl -s -X POST "$API/ask" -H "Authorization: Bearer $1" -H 'Content-Type: application/json' \
    -d "$($PY -c 'import json,sys; print(json.dumps({"question": sys.argv[1]}))' "$2")" |
    $PY -c '
import json, sys
r = json.load(sys.stdin)
print("  answer :", r["answer"][:400].replace("\n", " "))
for s in r["sources"][:3]:
    print("  [%s] %s  %s  -  %s  (%s)" % (s["n"], s["date"][:10], s["sender"], s["subject"], s["api_url"]))
'
}

status() { curl -s -m 30 -o /dev/null -w '%{http_code}' "$@"; }

Q="What did Sarah say about the Q4 budget?"
echo; echo "== 1. Same question, two users =="
echo "alex:   $Q";   ask "$ALEX_TOKEN" "$Q"
echo "jordan: $Q";   ask "$JORDAN_TOKEN" "$Q"

echo; echo "== 2. Jordan asks about Alex's private project =="
ask "$JORDAN_TOKEN" "What is the sandbox rate limit for PayFlow?"

echo; echo "== 3. Direct access to another user's email id =="
JORDAN_EMAIL_ID=$(curl -s -X POST "$API/ask" -H "Authorization: Bearer $JORDAN_TOKEN" \
  -H 'Content-Type: application/json' -d '{"question":"MediSupply contract renewal"}' |
  $PY -c 'import json,sys; print(json.load(sys.stdin)["sources"][0]["email_id"])')
echo "jordan GET /emails/$JORDAN_EMAIL_ID → HTTP $(status -H "Authorization: Bearer $JORDAN_TOKEN" "$API/emails/$JORDAN_EMAIL_ID")"
echo "alex   GET /emails/$JORDAN_EMAIL_ID → HTTP $(status -H "Authorization: Bearer $ALEX_TOKEN" "$API/emails/$JORDAN_EMAIL_ID")  (not found: invisible to alex)"

echo; echo "== 4. Missing / forged tokens =="
echo "no token     → HTTP $(status "$API/me")"
echo "forged token → HTTP $(status -H 'Authorization: Bearer erag_forged' "$API/me")"

echo; echo "== 5. Database level: the app role without a user sees nothing =="
psql -X -q -d emailrag -U emailrag_app -c "SELECT count(*) AS visible_chunks_without_user FROM chunks;"
psql -X -q -d emailrag -U emailrag_app -c "SET app.user_id = 'alex'; SELECT user_id, count(*) FROM chunks GROUP BY 1;"
