"""Command-line interface.

    emailrag init                         create tables / indexes
    emailrag ingest alice data/alice      ingest .eml/.mbox files for a user
    emailrag gmail alice                  ingest from a Gmail account
    emailrag ask alice "What did Sarah say about the Q4 budget?"
    emailrag chat alice                   interactive session
    emailrag show alice 42                print a stored email
    emailrag stats                        what is indexed
"""

from __future__ import annotations

import logging
from pathlib import Path

import typer
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.table import Table

from . import db, embeddings
from .config import get_settings
from .ingest import iter_emails
from .pipeline import Answer, IngestReport, ask, ingest

app = typer.Typer(add_completion=False, help="Local RAG over your email.")
console = Console()


@app.callback()
def _main(verbose: bool = typer.Option(False, "--verbose", "-v")) -> None:
    logging.basicConfig(level=logging.INFO if verbose else logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    for noisy in ("httpx", "sentence_transformers", "transformers"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


@app.command()
def init(reset: bool = typer.Option(False, help="Drop all tables first (deletes data).")) -> None:
    """Create the database schema."""
    db.init_schema(reset=reset)
    console.print("[green]Schema ready.[/green]")


users_app = typer.Typer(help="Manage users and their API tokens (admin).")
app.add_typer(users_app, name="users")


@users_app.command("create")
def users_create(
    user_id: str,
    name: str = typer.Option(None, help="Display name."),
) -> None:
    """Create USER_ID (or rotate their token) and print a new API token once."""
    existed = db.user_exists(user_id)
    token = db.create_user(user_id, name)
    action = "Rotated token for" if existed else "Created user"
    console.print(f"[green]{action} {user_id}.[/green] API token (shown once, store it safely):")
    console.print(token, soft_wrap=True, highlight=False)


@users_app.command("list")
def users_list() -> None:
    """List users (tokens are never shown, only stored as hashes)."""
    t = Table(title="Users")
    for col in ("user", "name", "emails", "created"):
        t.add_column(col)
    for u in db.list_users():
        t.add_row(u["user_id"], u["display_name"] or "", str(u["emails"]), f"{u['created_at']:%Y-%m-%d %H:%M}")
    console.print(t)


def _require_user(user_id: str) -> None:
    if not db.user_exists(user_id):
        console.print(f"[red]Unknown user '{user_id}'.[/red] Create it first: emailrag users create {user_id}")
        raise typer.Exit(1)


def _print_ingest(user_id: str, r: IngestReport) -> None:
    t = Table(title=f"Ingest report – {user_id}", show_header=False)
    t.add_row("emails seen / new", f"{r.emails_seen} / {r.emails_new}")
    t.add_row("attachments", str(r.attachments))
    t.add_row("chunks embedded", str(r.chunks))
    t.add_row("model load (one-off)", f"{r.model_load_s:.2f} s")
    t.add_row("parse time", f"{r.parse_s:.2f} s")
    t.add_row("embedding time", f"{r.embed_s:.2f} s ({r.chunks_per_s:.1f} chunks/s)")
    t.add_row("store time", f"{r.store_s:.2f} s")
    console.print(t)


@app.command("ingest")
def ingest_cmd(user_id: str, path: Path = typer.Argument(..., exists=True)) -> None:
    """Ingest .eml / .mbox files (or a directory of them) for USER_ID."""
    _require_user(user_id)
    with console.status("Loading embedding model and ingesting…"):
        report = ingest(user_id, iter_emails(path))
    _print_ingest(user_id, report)


@app.command()
def gmail(
    user_id: str,
    query: str = typer.Option("newer_than:365d", help="Gmail search query."),
    max_messages: int = typer.Option(500),
) -> None:
    """Ingest directly from Gmail (read-only OAuth)."""
    from .ingest.gmail import iter_gmail

    _require_user(user_id)
    with console.status("Fetching from Gmail and ingesting…"):
        report = ingest(user_id, iter_gmail(user_id, query=query, max_messages=max_messages))
    _print_ingest(user_id, report)


def _ask_streaming(user_id: str, question: str, **kwargs) -> Answer:
    """Run ask() while rendering the answer live as tokens arrive."""
    from rich.live import Live

    text: list[str] = []

    def panel():
        body = Markdown("".join(text)) if text else "[dim]searching your email…[/dim]"
        return Panel(body, title=question, border_style="cyan")

    with Live(panel(), console=console, refresh_per_second=12) as live:
        def on_token(tok: str) -> None:
            text.append(tok)
            live.update(panel())

        answer = ask(user_id, question, on_token=on_token, **kwargs)
        text[:] = [answer.answer or "_(no answer)_"]
        live.update(panel())
    return answer


def _print_answer(a: Answer, show_timings: bool = True, show_text: bool = False) -> None:
    if show_text:
        console.print(Panel(Markdown(a.answer or "_(no answer)_"), title=a.question, border_style="cyan"))
    if a.sources:
        t = Table(title="Sources", show_lines=False)
        t.add_column("#", justify="right")
        t.add_column("Date")
        t.add_column("From")
        t.add_column("Subject")
        t.add_column("Link / id", overflow="fold")  # never truncate: links must stay usable
        for i, c in enumerate(a.sources, start=1):
            subj = c.subject + (f"  📎 {c.attachment_filename}" if c.attachment_filename else "")
            t.add_row(str(i), f"{c.sent_at:%Y-%m-%d}", c.sender_name, subj, c.link or f"email #{c.email_id}")
        console.print(t)
    if show_timings:
        an = a.analysis
        if an:
            fmt = lambda d: d.strftime("%Y-%m-%d") if d else "-"  # noqa: E731
            console.print(
                f"[dim]query analysis: intent={an.intent} sender={an.sender or '-'} "
                f"dates={fmt(an.date_from)}..{fmt(an.date_to)} keywords={an.search_query!r}[/dim]"
            )
        console.print(f"[dim]timings (ms): {a.timings.as_dict()}[/dim]")
        for note in a.notes:
            console.print(f"[dim]note: {note}[/dim]")


@app.command("ask")
def ask_cmd(
    user_id: str,
    question: str,
    mode: str = typer.Option("hybrid", help="vector | keyword | hybrid"),
    rerank: bool = typer.Option(None, "--rerank/--no-rerank"),
    analysis: bool = typer.Option(None, "--analysis/--no-analysis"),
) -> None:
    """Answer a question from USER_ID's emails."""
    import time

    with console.status("Loading models…"):
        t0 = time.perf_counter()
        embeddings.warm_up(get_settings().use_reranker if rerank is None else rerank)
        load_s = time.perf_counter() - t0
    a = _ask_streaming(user_id, question, mode=mode, use_reranker=rerank, use_analysis=analysis)
    _print_answer(a)
    console.print(f"[dim]one-off model load: {load_s:.1f} s (not included above; use `chat` to keep models loaded)[/dim]")


@app.command()
def chat(user_id: str) -> None:
    """Interactive question loop (models stay loaded between questions)."""
    with console.status("Loading models…"):
        embeddings.warm_up(get_settings().use_reranker)
    console.print(f"[bold]Chatting as {user_id}.[/bold] Empty line to exit.")
    while question := console.input("[bold cyan]? [/bold cyan]").strip():
        a = _ask_streaming(user_id, question)
        _print_answer(a)


@app.command()
def show(user_id: str, email_id: int) -> None:
    """Print a stored email (to verify a cited source)."""
    row = db.get_email(user_id, email_id)
    if not row:
        console.print("[red]Not found.[/red]")
        raise typer.Exit(1)
    console.print(
        Panel(
            f"From: {row['sender_name']} <{row['sender_email']}>\nTo: {', '.join(row['recipients'])}\n"
            f"Date: {row['sent_at']}\nLink: {row['link']}\n\n{row['body']}",
            title=row["subject"],
        )
    )


@app.command()
def serve(
    host: str = typer.Option("127.0.0.1", help="Bind address (keep it local unless behind TLS)."),
    port: int = typer.Option(8791),
) -> None:
    """Run the HTTP API (token-authenticated, one mailbox per token)."""
    import uvicorn

    uvicorn.run("emailrag.api:app", host=host, port=port, log_level="info")


@app.command()
def stats(user_id: str = typer.Argument(None)) -> None:
    """Show what is indexed per user."""
    t = Table(title="Index")
    for col in ("user", "emails", "attachments", "chunks", "first", "last"):
        t.add_column(col)
    for r in db.stats(user_id):
        t.add_row(r["user_id"], str(r["emails"]), str(r["attachments"]), str(r["chunks"]),
                  f"{r['first']:%Y-%m-%d}", f"{r['last']:%Y-%m-%d}")
    console.print(t)


if __name__ == "__main__":
    app()
