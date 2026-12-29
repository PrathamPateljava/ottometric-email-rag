"""Offline tests (no database / models needed)."""

from pathlib import Path

import pytest

from emailrag.chunking import _split_words, chunk_email
from emailrag.ingest import iter_emails
from emailrag.ingest.parsers import parse_bytes, strip_quoted_reply
from emailrag.models import RetrievedChunk
from emailrag.retrieval import rrf_fuse

DATA = Path(__file__).resolve().parent.parent / "data" / "emails"


def test_strip_quoted_reply():
    body = "Sounds good.\n\nOn Tue, Oct 3, 2026 at 9:14 AM Sarah Chen <s@x.com> wrote:\n> old text\n> more"
    assert strip_quoted_reply(body) == "Sounds good."


def test_parse_minimal_eml():
    raw = (
        b"From: Sarah Chen <Sarah@Example.com>\r\nTo: a@x.com, b@x.com\r\nCc: c@x.com\r\n"
        b"Subject: Q4 budget\r\nDate: Thu, 02 Oct 2026 11:05:00 -0500\r\n\r\nHello there.\r\n"
    )
    mail = parse_bytes(raw)
    assert mail.sender_name == "Sarah Chen"
    assert mail.sender_email == "sarah@example.com"
    assert mail.recipients == ["a@x.com", "b@x.com", "c@x.com"]
    assert mail.sent_at.utcoffset().total_seconds() == -5 * 3600
    assert mail.message_id  # synthesized when missing


def test_split_respects_window_and_overlap():
    text = "\n\n".join(" ".join(f"w{p}_{i}" for i in range(40)) for p in range(10))  # 400 words
    windows = _split_words(text, size=100, overlap=20)
    assert all(len(w.split()) <= 120 for w in windows)
    assert len(windows) >= 4
    # overlap: each window starts with the tail of the previous one
    assert windows[1].split()[0] in windows[0].split()


@pytest.mark.skipif(not DATA.exists(), reason="run scripts/generate_synthetic.py first")
def test_synthetic_dataset_parses_with_attachments():
    mails = list(iter_emails(DATA / "alex"))
    assert len(mails) > 20
    with_att = [m for m in mails if m.attachments]
    assert {a.filename for m in with_att for a in m.attachments} >= {"Q4_Budget_Summary.pdf", "API_Integration_Spec.docx"}
    assert all(a.text for m in with_att for a in m.attachments)  # text extracted
    budget = next(m for m in mails if "final allocations" in m.subject)
    chunks = chunk_email(budget)
    assert any(c.attachment_filename == "Q4_Budget_Summary.pdf" for c in chunks)
    assert all(c.content.startswith("Subject:") for c in chunks)


def _rc(i: int) -> RetrievedChunk:
    from datetime import datetime, timezone

    return RetrievedChunk(i, i, "", "", "", "", [], datetime.now(timezone.utc), None, None)


def test_rrf_prefers_items_ranked_by_both():
    a, b, c = _rc(1), _rc(2), _rc(3)
    fused = rrf_fuse([[a, b, c], [c, b]], k=60)
    assert fused[0].chunk_id == 2 or fused[0].chunk_id == 3
    assert fused[-1].chunk_id == 1


# ---------------------------------------------------------------- query rules
from datetime import date as _date  # noqa: E402

from emailrag.query_rules import _LATEST, _SUMMARY, parse_dates  # noqa: E402

TODAY = _date(2026, 12, 10)  # a Thursday


@pytest.mark.parametrize(
    "question, start, end",
    [
        ("What did Dev send me last week?", "2026-12-03", "2026-12-11"),
        ("emails since November 1", "2026-11-01", None),
        ("anything from Lena before Oct 15?", None, "2026-10-15"),
        ("What did marketing send in October?", "2026-10-01", "2026-11-01"),
        ("what happened last month", "2026-11-01", "2026-12-01"),
        ("what did I get yesterday", "2026-12-09", "2026-12-10"),
        # a month used as a topic is NOT a time window
        ("What were the results of the October webinar?", None, None),
        ("What did Sarah say about the Q4 budget?", None, None),
    ],
)
def test_parse_dates(question, start, end):
    got_from, got_to = parse_dates(question, TODAY)
    assert (got_from.date().isoformat() if got_from else None) == start
    assert (got_to.date().isoformat() if got_to else None) == end


def test_intent_rules():
    assert _LATEST.search("When did I last hear from the marketing team?")
    assert not _LATEST.search("What did Dev send me last week?")
    assert _SUMMARY.search("Summarize all conversations about the product launch")
    assert not _SUMMARY.search("What did beta customers think of the new dashboard?")
