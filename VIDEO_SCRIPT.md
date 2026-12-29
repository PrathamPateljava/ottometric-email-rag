# Video script: emailrag walkthrough (~7 minutes)

Two windows: a terminal (large font, dark theme) and an editor or browser for the diagram and
reports. **Bold** lines are what you say (adjust them to your own words). `Code` is what you type.

---

## Before you hit record

1. Quit heavy apps (browsers with many tabs, Docker, etc.). Answers take 4–5 s on a free
   machine, but 15+ s when the Mac is swapping.
2. Make sure Ollama is running and warm it up:
   ```bash
   ollama run qwen3.5:4b "hi" --verbose
   ```
3. Open the terminal in the project with the virtualenv active:
   ```bash
   cd ~/Documents/ottometric && source .venv/bin/activate && export HF_HUB_OFFLINE=1 && clear
   ```
4. **Don't show on camera:** the `secrets/` folder, `emailrag users create` output (it prints an
   API token), or the Gmail OAuth browser flow. The demo script never prints tokens, so it's safe.
5. Optional: run every command below once off camera, so nothing surprises you.

---

## Scene 1: The problem (0:00–0:30)

*Show: README title, or just your face.*

**"Email holds a lot of what we know (budgets, decisions, who said what), but searching it is
painful. I built emailrag: you ask questions about your inbox in plain English and get answers
with links to the exact emails. Everything runs locally on this laptop. The language model, the
embeddings and the database: no email content ever goes to a cloud AI."**

---

## Scene 2: Architecture in layers (0:30–2:00)

*Show: the diagram at the top of `ARCHITECTURE.md`. Point at each layer as you say it.*

**"It's built in six layers, and each one only talks to the one below it."**

1. **"Ingestion. It reads mail from the Gmail API (read-only), or from .mbox and .eml files. It
   strips HTML and quoted replies, and extracts text from PDF and Word attachments. Every email
   keeps a link back to the original."**
2. **"Indexing. Emails are split into roughly 300-word chunks. Each chunk is prefixed with its
   subject, sender and date, then turned into a 1024-number vector by Qwen3-Embedding, a small
   open-source model."**
3. **"Storage. Postgres with pgvector holds the text and the vectors, with two indexes: HNSW for
   meaning and full-text for exact words. Postgres row-level security keeps every user's mail
   separate."**
4. **"Retrieval. For a question, it pulls out any sender or date, runs a meaning search and a
   keyword search together, merges them, and then a cross-encoder reranks the top 20."**
5. **"Answering. The best six chunks go to Qwen 3.5 4B, running locally in Ollama. The prompt
   tells it to answer only from those numbered sources and cite them."**
6. **"Interfaces. A command-line tool, plus an HTTP API with per-user tokens."**

---

## Scene 3: The data (2:00–2:30)

*Show: terminal.*

```bash
emailrag stats
```

**"I generated synthetic mailboxes for two people at different companies, Alex and Jordan, with
PDF and Word attachments, and I also connected a real Gmail account. Here you can see the email
and chunk counts per user."**

Optional: open `data/emails/alex/` in Finder for a second to show the .eml files.

---

## Scene 4: Asking questions (2:30–4:30)

*Show: terminal. Use `chat` so the models stay loaded and every answer is fast.*

```bash
emailrag chat alex
```

Type these one at a time. After each answer, point at the sources table.

1. `What did Sarah say about the Q4 budget?`
   **"It found Sarah's emails, answered with the $1.2M figure, and cited them. Each number in
   brackets matches a row in the sources table."**
2. `Show me emails discussing the API integration project`
   **"That one pulls in text from attachments too, not just email bodies."**
3. `When did I last hear from the marketing team?`
   **"For 'last' or 'latest' questions, it detects the intent and sorts by date, so it answers
   about the newest email."**
4. `Summarize all conversations about the product launch`
   **"Summaries draw on several emails, ordered by time."**

Point at the timings line once:
**"Every query logs how long each stage took. Search plus reranking is under a second. Most of
the time is the language model writing, and the text streams in as it's generated."**

Press Enter on an empty line to leave chat.

Then open one cited email:

```bash
emailrag show alex <id from the sources table>
```

---

## Scene 5: Multi-user isolation (4:30–5:45)

*Show: terminal.*

```bash
scripts/demo_multiuser.sh
```

**"This is the bonus part, multiple users. The script starts the HTTP API and acts as two users
with their own tokens."** Narrate each section as it prints:

1. **"Same question, two users. Alex gets Sarah Chen and $1.2M; Jordan gets a different Sarah and
   $2.8M. Neither sees the other's mail."**
2. **"Jordan asks about Alex's private project and gets nothing."**
3. **"If Alex asks for one of Jordan's email IDs directly, the API returns 404, as if it doesn't
   exist."**
4. **"No token, or a fake one, gets a 401."**
5. **"Most importantly, this is enforced by Postgres itself. The app connects as a restricted
   role, and with no user set it sees zero rows. Even a bug in my code can't leak another user's
   mail."**

---

## Scene 6: Real Gmail (5:45–6:30)

*Show: terminal, then browser.*

```bash
emailrag ask praxtordrax "What is WallStreetQuants offering and when is the info session?"
```

**"This is a real Gmail account connected through Google's read-only API. Google is only the
source. Parsing, embedding, search and the model all run here."** Click (or copy) one of the
`mail.google.com` links in the sources table and show it opening the exact email in Gmail.

---

## Scene 7: Results and trade-offs (6:30–7:15)

*Show: `reports/evaluation.md`.*

**"I evaluated it on 18 labelled questions. Hybrid search plus reranking finds the right email
99% of the time and ranks it first 89% of the time, better than vector-only or keyword-only
search."**

**"I also worked on speed. End-to-end time went from about 19 seconds to 6–9, with the first
words after about 4–5 seconds. The main changes: a smaller reranker, rule-based query
understanding instead of asking the LLM, and running the embedding models on the CPU so they
don't compete with the language model for memory."**

**"The limits: a 4B model sometimes gets nuanced questions wrong, it's tuned for a 16 GB laptop,
and the test set is small. Swapping in a bigger model is a one-line config change."**

**"That's emailrag: private, local, cited answers over your email. Thanks for watching."**

---

## If something goes wrong while recording

| Problem | Fix |
|---|---|
| First answer takes 20+ s | Models are loading. Stay in `chat`, or cut that part out. |
| Every answer is slow | Memory pressure. Quit apps and run `ollama ps` to check that only one model is loaded. |
| Demo script says the port is in use | `EMAILRAG_PORT=8792 scripts/demo_multiuser.sh` |
| Demo script says a token is missing | Tokens were reset. Recreate them off camera and update `secrets/demo_tokens.env`. |
