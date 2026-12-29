"""Rule-based query analysis: the fast, deterministic default.

It produces the same :class:`~emailrag.llm.QueryAnalysis` as the LLM analyser,
in about a millisecond instead of about 3.5 s of 9B decoding. Rules are also
*safer* for the parts that become filters:

* **sender**: only names of people/lists that actually appear as senders in
  this user's mailbox can match, and only next to a cue ("from X", "X said",
  "hear from X"). The LLM analyser sometimes invented senders from topic
  words ("launch", "beta customers").
* **dates**: only explicit windows ("last week", "since November 1",
  "in October"). A month used as a topic ("the October webinar") does not
  become a filter.
* **intent**: "latest" / "summary" from cue words.

Use ``EMAILRAG_QUERY_ANALYSIS_MODE=llm`` to switch to the LLM analyser.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache

from . import db
from .llm import QueryAnalysis

MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july",
     "august", "september", "october", "november", "december"], start=1)}
MONTHS.update({k[:3]: v for k, v in list(MONTHS.items())})
_MONTH_RE = "(" + "|".join(sorted(MONTHS, key=len, reverse=True)) + r")\.?"

_SENDER_VERBS = (
    r"say|said|says|send|sent|sends|write|wrote|writes|mention|mentioned|tell|told|"
    r"ask|asked|reply|replied|share|shared|email|emailed|propose|proposed|think|thought|want|wanted"
)
_GENERIC_LOCALPARTS = {"info", "noreply", "no-reply", "hello", "team", "mail", "admin"}

_LATEST = re.compile(
    r"\b(latest|most recent(ly)?|newest|recently|last (time|email|message|heard|update)|"
    r"(did|have) i last|last hear|when was the last)\b", re.I)
_SUMMARY = re.compile(
    r"\b(summari[sz]e|summary|overview|recap|all (the )?(conversations|emails|threads|messages|discussions))\b", re.I)


def _utc(d: date) -> datetime:
    return datetime(d.year, d.month, d.day, tzinfo=timezone.utc)


def _month_window(year: int, month: int) -> tuple[date, date]:
    start = date(year, month, 1)
    end = date(year + (month == 12), month % 12 + 1, 1)
    return start, end


def parse_dates(q: str, today: date) -> tuple[datetime | None, datetime | None]:
    """Explicit time windows only. Returns (date_from, date_to_exclusive)."""
    ql = q.lower()
    tomorrow = today + timedelta(days=1)

    if re.search(r"\byesterday\b", ql):
        return _utc(today - timedelta(days=1)), _utc(today)
    if re.search(r"\btoday\b", ql):
        return _utc(today), _utc(tomorrow)
    if m := re.search(r"\b(?:last|past) (\d{1,3}) days\b", ql):
        return _utc(today - timedelta(days=int(m.group(1)))), _utc(tomorrow)
    if re.search(r"\b(?:last|past) week\b", ql):
        return _utc(today - timedelta(days=7)), _utc(tomorrow)
    if re.search(r"\bthis week\b", ql):
        return _utc(today - timedelta(days=today.weekday())), _utc(tomorrow)
    if re.search(r"\b(?:last|past) month\b", ql):
        first_this = today.replace(day=1)
        start, end = _month_window((first_this - timedelta(days=1)).year, (first_this - timedelta(days=1)).month)
        return _utc(start), _utc(end)
    if re.search(r"\bthis month\b", ql):
        return _utc(today.replace(day=1)), _utc(tomorrow)

    def month_day(m: re.Match) -> date:
        month = MONTHS[m.group(1)]
        day = int(m.group(2)) if m.group(2) else 1
        year = int(m.group(3)) if m.group(3) else (today.year if month <= today.month else today.year - 1)
        return date(year, month, day)

    md = _MONTH_RE + r"(?:\s+(\d{1,2})(?:st|nd|rd|th)?)?(?:,?\s+(\d{4}))?"
    if m := re.search(r"\b(?:since|after|from)\s+" + md, ql):
        return _utc(month_day(m)), None
    if m := re.search(r"\bbefore\s+" + md, ql):
        return None, _utc(month_day(m))
    if m := re.search(r"\b(?:in|during|throughout)\s+" + _MONTH_RE + r"(?:\s+(\d{4}))?\b", ql):
        month = MONTHS[m.group(1)]
        year = int(m.group(2)) if m.group(2) else (today.year if month <= today.month else today.year - 1)
        start, end = _month_window(year, month)
        return _utc(start), _utc(end)
    return None, None


@lru_cache(maxsize=64)
def _sender_aliases(user_id: str) -> dict[str, str]:
    """alias (lower-case) → value to use as the sender filter.

    Built from this user's own senders: full names, first names, and
    role-style mailbox names (marketing@, support@, …).
    """
    with db.connect(user_id) as conn:
        rows = conn.execute(
            "SELECT DISTINCT sender_name, sender_email FROM emails WHERE user_id = %s", (user_id,)
        ).fetchall()
    aliases: dict[str, str] = {}
    for r in rows:
        name = (r["sender_name"] or "").strip()
        local, _, _domain = (r["sender_email"] or "").partition("@")
        if name and "@" not in name:
            aliases[name.lower()] = name
            first = name.split()[0]
            if len(first) > 2:
                aliases.setdefault(first.lower(), first)
        if local and "." not in local and local not in _GENERIC_LOCALPARTS:
            aliases.setdefault(local.lower(), local)  # e.g. marketing@ → "marketing"
    return aliases


def clear_cache() -> None:
    _sender_aliases.cache_clear()


def find_sender(q: str, user_id: str) -> str | None:
    aliases = _sender_aliases(user_id)
    if not aliases:
        return None
    names = "|".join(re.escape(a) for a in sorted(aliases, key=len, reverse=True))
    patterns = [
        rf"\b(?:from|by|hear from|heard from)\s+(?:the\s+)?({names})\b",
        rf"\b({names})(?:'s)?\s+(?:team\s+)?(?:{_SENDER_VERBS})\b",
        rf"\bdid\s+({names})\s+(?:{_SENDER_VERBS})\b",
    ]
    for pat in patterns:
        if m := re.search(pat, q, re.I):
            return aliases[m.group(1).lower()]
    return None


def analyze_query(question: str, user_id: str, today: date | None = None) -> QueryAnalysis:
    today = today or date.today()
    date_from, date_to = parse_dates(question, today)
    if _SUMMARY.search(question):
        intent = "summary"
    elif _LATEST.search(question):
        intent = "latest"
    else:
        intent = "lookup"
    return QueryAnalysis(
        sender=find_sender(question, user_id),
        date_from=date_from,
        date_to=date_to,
        intent=intent,
        search_query=question,
    )
