# Evaluation report

**Setup:** 16 GB Apple M4 MacBook Air, everything local. Default configuration: Qwen3.5-4B (Q4_K_M,
Ollama), Qwen3-Embedding-0.6B, ms-marco-MiniLM-L12-v2 reranker, rule-based query analysis, top 6 chunks.

**Test set:** 18 labelled questions over the two synthetic mailboxes (alex: 32 emails, jordan: 9),
covering the four example queries from the brief plus lookups, numbers, dates, attachments and
cross-user questions ([eval/questions.json](eval/questions.json)). Each question lists the emails that
contain its answer. Reproduce with `python scripts/evaluate.py --generate`; the raw output, including
every generated answer, is in [reports/evaluation.md](reports/evaluation.md).

The machine was running about 23 GB into swap during these measurements, so latency varies from run
to run; both a typical and a better run are reported.

## 1. Performance benchmarks

### Retrieval accuracy

| Strategy | Recall@6 | Hit@1 | MRR |
|---|---|---|---|
| Vector only | 0.98 | 0.89 | 0.94 |
| Keyword only | 0.95 | 0.78 | 0.88 |
| Hybrid (RRF) | **1.00** | 0.89 | 0.94 |
| **Hybrid + rerank (default)** | 0.99 | **0.89** | **0.94** |

*Recall@6:* share of an answer's emails that appear in the context. *Hit@1:* the top result is a
correct email. *MRR:* mean of 1 / rank of the first correct email.

### Response times (18 questions, default configuration)

| Stage | p50 | p95 |
|---|---|---|
| Query analysis (rules) | 1 ms | 3 ms |
| Query embedding | 82 ms | 100 ms |
| Retrieval (HNSW + full-text, fused) | 9 ms | 10 ms |
| Rerank (20 candidates) | 220 ms | 295 ms |
| **Time to first token** (what the user waits for) | **5.1 s** (best run 4.0 s) | 7.7 s |
| Answer complete | 8.7 s | 13.1 s |
| **End to end** | **9.2 s** (best run 6.2 s) | 13.5 s |

Search is under 0.35 s in total; **over 95% of the time is the LLM**. Answers stream, so text starts
appearing at the time-to-first-token mark.

### Ingestion

| | Synthetic data | Real Gmail (dummy account) |
|---|---|---|
| Emails | 41 (with PDF/DOCX attachments) | 200 (mostly promotional HTML) |
| Chunks | — | 427 |
| Embedding speed (CPU) | 4–10 chunks/s | 1.0 chunk/s (machine heavily swapping) |
| One-off model load | ~20 s cold, ~7–9 s warm | 8.9 s |

## 2. Accuracy observations

- **The four example queries all work.** "Sarah / Q4 budget" returns Sarah Chen's $1.2M breakdown with
  citations; "API integration" lists five PayFlow emails, including details from the attached
  technical spec; "last heard from marketing" answers December 4 (the newest marketing email);
  "product launch" summarises budget, dates, marketing and readiness threads in date order.
- **Hybrid beats either retriever alone.** Keyword search misses paraphrases; vector search
  occasionally misses exact tokens. Fused, recall reaches 1.00.
- **The reranker didn't change the scores on this small corpus.** The numbers are near the ceiling with
  41 emails. It is kept because real mailboxes have many near-duplicates, and it costs 0.2 s.
- **Weakest retrieval cases:** "Are we over budget on cloud costs?" (MRR 0.33: the answering email says
  "AWS", not "cloud") and "last heard from marketing" (MRR 0.50 before the date ordering).
- **Answer quality, 4B vs 9B:** the two models agree on 16 of 18 questions. The 4B misread a "latest"
  question (fixed by naming the newest email in the prompt) and attributed a cost to "Engineering"
  instead of "AWS". **Both** models get "Who owns the go/no-go meeting?" partly wrong: the right
  emails are retrieved (checklist: Rachel), but the answer also names Alex.
- **Cross-user questions return nothing.** Jordan asking about Alex's PayFlow project gets no PayFlow
  information; the same "Sarah / Q4 budget" question gives each user only their own Sarah.
- **Real Gmail:** on the dummy account, "What is WallStreetQuants offering and when is the info
  session?" returned a correct answer citing 6 WallStreetQuants emails, each linking to the message in
  Gmail. Retrieval took 37 ms and rerank 0.7 s; generation took 22 s because of memory pressure.

## 3. Challenges encountered and solutions

| Challenge | What happened | Solution | Result |
|---|---|---|---|
| **Latency** | First version: 19.3 s end to end, nothing on screen until the end. Profiling: 5.5 s for the LLM to write JSON query analysis, 13 s for the answer. | Rule-based query analysis; stream the answer; Qwen3.5-9B → 4B | 19.3 s → 6.2–9.2 s end to end; first words after 4–5 s |
| **GPU memory contention** | Running the embedder and reranker on Apple's GPU alongside Ollama pushed 16 GB into swap: query embedding 54 ms → 14 s, rerank 0.8 s → 40 s. | Run the small models on CPU in fp32 | 66 ms embedding, 0.24 s rerank |
| **Slow reranker** | bge-reranker-v2-m3 took 7.3 s per query on CPU. | Measured three rerankers; picked MiniLM-L12 | 0.2 s, same retrieval quality |
| **Hard date filters dropped answers** | "Results of the October webinar" were sent on Nov 3, so an October filter excluded them (recall 0). | Dates became a soft boost in the fusion | Recall 0 → 1 on that question |
| **Small LLMs as query analysers** | 4B invented senders ("launch", "beta customers"), 14/20 agreement with the 9B; 0.8B copied the prompt's example, 2/20. | Deterministic rules matching only senders that exist in the mailbox | ~1 ms, no invented filters |
| **Intent over-predicted "summary"** | Lookup questions had their context re-sorted by date. | Tighter rules; MRR scored on relevance order | Fixed |
| **4B answered about the wrong "latest" email** | It picked an older email for "last heard from marketing". | Prompt names the newest email explicitly | Fixed |
| **Trimming low-score chunks** (tried) | Cut first-token time 4.0 s → 2.8 s, but the reranker scored the "AWS" email low and dropped it (recall 0.99 → 0.93). | Left off by default (`rerank_margin=0`) | Quality kept |
| **Packaging** | Homebrew's pgvector bottle only targets PG 18+. | Built pgvector 0.8.1 from source for PG 17 | Documented in README |
| **Gmail OAuth** | First sign-in failed with `403 access_denied`. | Add the account as a test user on the OAuth consent screen (app stays in Testing mode) | Documented in README |

## 4. Limitations and future improvements

| Limitation | Impact | Improvement |
|---|---|---|
| Latency is dominated by the LLM, and is sensitive to memory pressure | 4–5 s to first words on a free machine, 15+ s when swapping | MLX build of the model; a stronger reranker so the context can be trimmed safely; more memory bandwidth |
| A 4B model can misread context | The go/no-go answer is partly wrong even though retrieval is right | A larger model (one setting: `EMAILRAG_LLM_MODEL=qwen3.5:9b`), or a verification pass that checks each claim against its cited source |
| Rule-based analysis covers common phrasings only | Misses "anything Sarah flagged" or "two Tuesdays ago" (fails safe: no filter, search still runs) | Optional LLM analyser (already available, ~3.5 s), or a small fine-tuned classifier |
| Sender matching is substring-based | "marketing" doesn't resolve to priya.nair@… | Learn aliases and team membership from headers and signatures |
| Small, synthetic test set | Scores are near the ceiling; the reranker's value isn't visible | Larger labelled set from a real mailbox (newsletters, long threads, near-duplicates) |
| CPU embedding is slow for big mailboxes | ~4–10 chunks/s, so 10k emails takes 15–30 min | Batch on GPU when Ollama is idle; incremental Gmail sync with `historyId` |
| Not indexed | Images, scanned PDFs, calendar invites, Google Drive | OCR (e.g. Tesseract), ICS parsing, a Drive connector |
| Auth is minimal | Tokens don't expire; local Postgres uses `trust` | Expiring tokens or OAuth sign-in; password/cert auth for the app role |
