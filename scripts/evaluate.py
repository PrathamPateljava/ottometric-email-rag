"""Retrieval-quality and latency evaluation.

For each labelled question in ``eval/questions.json`` this compares four
retrieval strategies on the same (cached) query analysis:

    vector            dense similarity only
    keyword           Postgres full-text only
    hybrid            vector + keyword fused with RRF
    hybrid+rerank     hybrid, then cross-encoder reranking   (the default)

Metrics (email level, over the final context the LLM would see):
    recall@k   share of relevant emails that made it into the context
    hit@1      the top-ranked chunk is from a relevant email
    MRR        mean reciprocal rank of the first relevant email

With ``--generate`` it also produces answers with the default strategy and
records end-to-end latency (analysis, embedding, retrieval, rerank, generation).

Writes ``reports/evaluation.md`` and ``reports/evaluation.json``.

Usage:  python scripts/evaluate.py [--generate]
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from emailrag import db, embeddings, llm  # noqa: E402
from emailrag.config import get_settings  # noqa: E402
from emailrag.metrics import Timings  # noqa: E402
from emailrag.retrieval import analyze, retrieve  # noqa: E402

STRATEGIES = {
    "vector": dict(mode="vector", use_reranker=False),
    "keyword": dict(mode="keyword", use_reranker=False),
    "hybrid": dict(mode="hybrid", use_reranker=False),
    "hybrid+rerank": dict(mode="hybrid", use_reranker=True),
}


def email_keys(user_id: str) -> dict[int, str]:
    """Map emails.id → short label, e.g. '<alex-budget-3@northwind.io>' → 'budget-3'."""
    with db.connect(user_id) as conn:
        rows = conn.execute("SELECT id, message_id FROM emails WHERE user_id = %s", (user_id,)).fetchall()
    prefix = f"<{user_id}-"
    return {r["id"]: r["message_id"].removeprefix(prefix).split("@")[0] for r in rows}


def score(ranked_labels: list[str], relevant: set[str]) -> dict[str, float]:
    seen = list(dict.fromkeys(ranked_labels))  # unique, in rank order
    first = next((i for i, lab in enumerate(seen, start=1) if lab in relevant), None)
    return {
        "recall": len(relevant & set(seen)) / len(relevant),
        "hit@1": 1.0 if seen and seen[0] in relevant else 0.0,
        "mrr": 1.0 / first if first else 0.0,
    }


def pct(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    values = sorted(values)
    return values[min(len(values) - 1, int(round(p * (len(values) - 1))))]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--generate", action="store_true", help="also generate answers and time them")
    parser.add_argument("--questions", type=Path, default=ROOT / "eval" / "questions.json")
    args = parser.parse_args()

    s = get_settings()
    questions = json.loads(args.questions.read_text())
    keys = {u: email_keys(u) for u in {q["user"] for q in questions}}

    print("Warming up models…")
    embeddings.warm_up(reranker=True)
    analyze("warm up", questions[0]["user"])
    llm._chat([{"role": "user", "content": "hi"}], num_predict=1)  # load the LLM

    results = []
    for q in questions:
        t = Timings()
        with t.track("query_analysis"):
            analysis = analyze(q["question"], q["user"])
        row = {"user": q["user"], "question": q["question"], "analysis_ms": t.stages["query_analysis"],
               "analysis": {"sender": analysis.sender, "intent": analysis.intent, "keywords": analysis.search_query,
                            "date_from": analysis.date_from, "date_to": analysis.date_to},
               "strategies": {}}
        for name, kwargs in STRATEGIES.items():
            timings = Timings()
            res = retrieve(q["user"], q["question"], timings, analysis=analysis, **kwargs)
            labels = [keys[q["user"]].get(c.email_id, "?") for c in res.ranked]
            row["strategies"][name] = {**score(labels, set(q["relevant"])), "retrieved": labels,
                                       "timings": timings.as_dict()}
        if args.generate:
            timings = Timings()
            timings.stages["query_analysis"] = row["analysis_ms"]
            started = time.perf_counter()
            res = retrieve(q["user"], q["question"], timings, analysis=analysis)
            parts: list[str] = []
            with timings.track("generation"):
                for tok in llm.stream_answer(q["question"], res.chunks, analysis.intent):
                    if not parts:  # latency the user feels: question asked → first word shown
                        timings.mark("time_to_first_token",
                                     row["analysis_ms"] + (time.perf_counter() - started) * 1000)
                    parts.append(tok)
            row["answer"] = "".join(parts).strip()
            row["e2e_timings"] = timings.as_dict()
        results.append(row)
        best = row["strategies"]["hybrid+rerank"]
        print(f"[{q['user']}] {q['question'][:60]:60s} recall={best['recall']:.2f} mrr={best['mrr']:.2f}")

    write_report(results, s, args.generate)


def write_report(results: list[dict], s, generated: bool) -> None:
    out = ROOT / "reports"
    out.mkdir(exist_ok=True)
    (out / "evaluation.json").write_text(json.dumps(results, indent=2, default=str))

    lines = [
        "# Evaluation report",
        "",
        f"- LLM: `{s.llm_model}` · query analysis: `{s.query_analysis_mode}" + (f" ({s.analysis_model or s.llm_model})" if s.query_analysis_mode == "llm" else "") + f"` · embeddings: `{s.embedding_model}` · reranker: `{s.reranker_model}`",
        f"- {len(results)} labelled questions · context size k={s.context_chunks} chunks",
        "",
        "## Retrieval quality by strategy",
        "",
        "| Strategy | Recall@k | Hit@1 | MRR | Retrieval p50 (ms) | Rerank p50 (ms) |",
        "|---|---|---|---|---|---|",
    ]
    for name in STRATEGIES:
        rows = [r["strategies"][name] for r in results]
        lines.append(
            f"| {name} | {statistics.mean(r['recall'] for r in rows):.2f} | "
            f"{statistics.mean(r['hit@1'] for r in rows):.2f} | {statistics.mean(r['mrr'] for r in rows):.2f} | "
            f"{statistics.median(r['timings'].get('retrieval', 0) for r in rows):.0f} | "
            f"{statistics.median(r['timings'].get('rerank', 0) for r in rows):.0f} |"
        )

    lines += ["", "## Latency (ms)", "", "| Stage | p50 | p95 |", "|---|---|---|"]
    stage_values: dict[str, list[float]] = {"query_analysis": [r["analysis_ms"] for r in results]}
    for r in results:
        for k, v in r["strategies"]["hybrid+rerank"]["timings"].items():
            if k != "total":
                stage_values.setdefault(k, []).append(v)
        for k, v in r.get("e2e_timings", {}).items():
            if k in ("generation", "total", "time_to_first_token"):
                stage_values.setdefault(f"{k} (end-to-end)" if k == "total" else k, []).append(v)
    for k, vals in stage_values.items():
        lines.append(f"| {k} | {pct(vals, 0.5):.0f} | {pct(vals, 0.95):.0f} |")

    lines += ["", "## Per question (hybrid+rerank)", "", "| User | Question | Recall | MRR | Retrieved emails |", "|---|---|---|---|---|"]
    for r in results:
        b = r["strategies"]["hybrid+rerank"]
        lines.append(f"| {r['user']} | {r['question']} | {b['recall']:.2f} | {b['mrr']:.2f} | {', '.join(dict.fromkeys(b['retrieved']))} |")

    if generated:
        lines += ["", "## Generated answers", ""]
        for r in results:
            lines += [f"**[{r['user']}] {r['question']}**", "", r.get("answer", ""), ""]

    (out / "evaluation.md").write_text("\n".join(lines) + "\n")
    print(f"Wrote {out / 'evaluation.md'}")


if __name__ == "__main__":
    main()
