"""Postgres + pgvector storage layer, with per-user isolation.

Schema
------
``users``        one row per user; API token stored only as a SHA-256 hash
``emails``       one row per email (metadata + body), unique per (user_id, message_id)
``attachments``  extracted attachment text, linked to its email
``chunks``       embedding units: text, ``vector`` embedding, and a generated
                 ``tsvector`` for full-text (keyword) search
``query_log``    per-question latency breakdown used for the metrics report

Isolation (defence in depth)
----------------------------
1. **Row-level security** on every data table:
   ``USING / WITH CHECK (user_id = current_setting('app.user_id'))``.
   ``FORCE ROW LEVEL SECURITY`` makes it apply to the table owner too.
2. The application connects as **``emailrag_app``**, a role that is not a
   superuser, does not own the tables, and cannot bypass RLS. It has no
   access to ``users`` at all; tokens are checked through a narrow
   ``SECURITY DEFINER`` function that returns only a user id.
3. :func:`connect` requires a ``user_id`` and sets ``app.user_id`` for the
   connection. If it isn't set, the policies match nothing, so a bug fails
   *closed*: empty results, never another user's rows.
4. Application SQL still filters on ``user_id`` as well, which also lets the
   planner use the ``user_id`` indexes.

Admin tasks (schema creation, cross-user stats) use a separate admin
connection (``admin_database_url``), which never serves user requests.

Indexes
-------
* HNSW (``vector_cosine_ops``) on ``chunks.embedding``: approximate nearest
  neighbour search; better recall/latency trade-off than IVFFlat and needs no
  training step, so it works from the very first insert.
* GIN on ``chunks.tsv``: full-text search.
* B-tree on ``(user_id, sent_at)`` and ``chunks.user_id``: user scoping and
  date filters/sorting.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import secrets
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime

import numpy as np
import psycopg
from pgvector.psycopg import register_vector
from psycopg import sql
from psycopg.rows import dict_row

from .config import get_settings
from .models import Chunk, Email, RetrievedChunk

log = logging.getLogger(__name__)

APP_ROLE = "emailrag_app"
USER_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,62}$")

SCHEMA_SQL = """
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS users (
    user_id       TEXT PRIMARY KEY,
    display_name  TEXT,
    token_hash    TEXT UNIQUE,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS emails (
    id            BIGSERIAL PRIMARY KEY,
    user_id       TEXT        NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    message_id    TEXT        NOT NULL,
    thread_id     TEXT,
    sender_name   TEXT        NOT NULL,
    sender_email  TEXT        NOT NULL,
    recipients    TEXT[]      NOT NULL DEFAULT '{{}}',
    subject       TEXT        NOT NULL,
    body          TEXT        NOT NULL,
    sent_at       TIMESTAMPTZ NOT NULL,
    link          TEXT,
    source        TEXT        NOT NULL DEFAULT 'file',
    ingested_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (user_id, message_id)
);
CREATE INDEX IF NOT EXISTS emails_user_sent_idx ON emails (user_id, sent_at DESC);

CREATE TABLE IF NOT EXISTS attachments (
    id            BIGSERIAL PRIMARY KEY,
    user_id       TEXT   NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    email_id      BIGINT NOT NULL REFERENCES emails(id) ON DELETE CASCADE,
    filename      TEXT   NOT NULL,
    content_type  TEXT,
    text          TEXT   NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS chunks (
    id                  BIGSERIAL PRIMARY KEY,
    user_id             TEXT   NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    email_id            BIGINT NOT NULL REFERENCES emails(id) ON DELETE CASCADE,
    chunk_index         INT    NOT NULL,
    attachment_filename TEXT,
    content             TEXT   NOT NULL,
    embedding           vector({dim}) NOT NULL,
    tsv                 tsvector GENERATED ALWAYS AS (to_tsvector('english', content)) STORED
);
CREATE INDEX IF NOT EXISTS chunks_user_idx ON chunks (user_id);
CREATE INDEX IF NOT EXISTS chunks_embedding_hnsw ON chunks
    USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64);
CREATE INDEX IF NOT EXISTS chunks_tsv_gin ON chunks USING gin (tsv);

CREATE TABLE IF NOT EXISTS query_log (
    id          BIGSERIAL PRIMARY KEY,
    user_id     TEXT  NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    question    TEXT  NOT NULL,
    timings_ms  JSONB NOT NULL,
    n_context   INT,
    llm_model   TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Token check for the app role, which has no access to `users` itself.
CREATE OR REPLACE FUNCTION emailrag_authenticate(p_token_hash TEXT) RETURNS TEXT
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public
    AS $$ SELECT user_id FROM users WHERE token_hash = p_token_hash $$;
REVOKE ALL ON FUNCTION emailrag_authenticate(TEXT) FROM PUBLIC;
"""

RLS_TABLES = ("emails", "attachments", "chunks", "query_log")

RLS_SQL = """
ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
ALTER TABLE {table} FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS user_isolation ON {table};
CREATE POLICY user_isolation ON {table}
    USING (user_id = current_setting('app.user_id', true))
    WITH CHECK (user_id = current_setting('app.user_id', true));
"""


# ---------------------------------------------------------------- connections


def _vector_session(conn: psycopg.Connection) -> None:
    register_vector(conn)
    # pgvector >= 0.8: keep scanning the HNSW graph when WHERE/RLS filters
    # (user_id, sender, dates) discard candidates, so filtered queries still
    # return the requested number of rows.
    try:
        conn.execute("SET hnsw.iterative_scan = relaxed_order")
        conn.execute("SET hnsw.ef_search = 100")
    except psycopg.errors.UndefinedObject:
        conn.rollback()


def validate_user_id(user_id: str) -> str:
    if not isinstance(user_id, str) or not USER_ID_RE.match(user_id):
        raise ValueError(
            f"invalid user id {user_id!r}: use 1-63 lowercase letters, digits, '.', '_' or '-'"
        )
    return user_id


@contextmanager
def connect(user_id: str):
    """Connection for one user's request, as the restricted app role.

    Row-level security limits every statement on this connection to
    ``user_id``'s rows, for reads and writes.
    """
    validate_user_id(user_id)
    with psycopg.connect(get_settings().database_url, row_factory=dict_row) as conn:
        _vector_session(conn)
        conn.execute("SELECT set_config('app.user_id', %s, false)", (user_id,))
        conn.commit()
        yield conn


@contextmanager
def connect_unscoped():
    """App-role connection with **no** user set. It sees no user data
    (RLS matches nothing); it is only used to authenticate tokens."""
    with psycopg.connect(get_settings().database_url, row_factory=dict_row) as conn:
        yield conn


@contextmanager
def connect_admin():
    """Owner/superuser connection for schema and admin tasks. Never used to serve a user."""
    with psycopg.connect(get_settings().admin_database_url, row_factory=dict_row) as conn:
        _vector_session(conn)
        yield conn


def init_schema(reset: bool = False) -> None:
    s = get_settings()
    with psycopg.connect(s.admin_database_url, autocommit=True) as conn:
        if reset:
            conn.execute("DROP TABLE IF EXISTS query_log, chunks, attachments, emails, users CASCADE")
        conn.execute(SCHEMA_SQL.format(dim=s.embedding_dim))
        for table in RLS_TABLES:
            conn.execute(RLS_SQL.format(table=table))

        # Restricted application role: can read/write data tables (subject to
        # RLS), can call the token check, and nothing else.
        exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (APP_ROLE,)).fetchone()
        if not exists:
            conn.execute(sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE").format(
                sql.Identifier(APP_ROLE)))
        role = sql.Identifier(APP_ROLE)
        conn.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
            sql.Identifier(conn.info.dbname), role))
        conn.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(role))
        conn.execute(sql.SQL("REVOKE ALL ON users FROM {}").format(role))
        for table in RLS_TABLES:
            conn.execute(sql.SQL("GRANT SELECT, INSERT, UPDATE, DELETE ON {} TO {}").format(
                sql.Identifier(table), role))
        conn.execute(sql.SQL("GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO {}").format(role))
        conn.execute(sql.SQL("GRANT EXECUTE ON FUNCTION emailrag_authenticate(TEXT) TO {}").format(role))


# ---------------------------------------------------------------- users & tokens


def hash_token(token: str) -> str:
    # Tokens are 256-bit random values, so a fast hash is enough (no
    # brute-force risk); only the hash is stored.
    return hashlib.sha256(token.encode()).hexdigest()


def create_user(user_id: str, display_name: str | None = None) -> str:
    """Create a user (or rotate their token) and return a new API token.

    The token is shown once; only its hash is stored.
    """
    validate_user_id(user_id)
    token = "erag_" + secrets.token_urlsafe(32)
    with connect_admin() as conn:
        conn.execute(
            """
            INSERT INTO users (user_id, display_name, token_hash) VALUES (%s, %s, %s)
            ON CONFLICT (user_id) DO UPDATE
              SET token_hash = EXCLUDED.token_hash,
                  display_name = COALESCE(EXCLUDED.display_name, users.display_name)
            """,
            (user_id, display_name, hash_token(token)),
        )
    return token


def authenticate(token: str) -> str | None:
    """Return the user id that owns ``token``, or ``None``."""
    if not token:
        return None
    with connect_unscoped() as conn:
        row = conn.execute("SELECT emailrag_authenticate(%s) AS user_id", (hash_token(token),)).fetchone()
    return row["user_id"] if row else None


def list_users() -> list[dict]:
    with connect_admin() as conn:
        return conn.execute(
            """
            SELECT u.user_id, u.display_name, u.created_at,
                   (SELECT count(*) FROM emails e WHERE e.user_id = u.user_id) AS emails
            FROM users u ORDER BY u.user_id
            """
        ).fetchall()


def user_exists(user_id: str) -> bool:
    with connect_admin() as conn:
        return conn.execute("SELECT 1 FROM users WHERE user_id = %s", (user_id,)).fetchone() is not None


# ---------------------------------------------------------------- writes


def insert_email(conn: psycopg.Connection, user_id: str, mail: Email) -> int | None:
    """Insert an email; returns its id, or ``None`` if it was already stored."""
    row = conn.execute(
        """
        INSERT INTO emails (user_id, message_id, thread_id, sender_name, sender_email,
                            recipients, subject, body, sent_at, link, source)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (user_id, message_id) DO NOTHING
        RETURNING id
        """,
        (
            user_id, mail.message_id, mail.thread_id, mail.sender_name, mail.sender_email,
            mail.recipients, mail.subject, mail.body, mail.sent_at, mail.link, mail.source,
        ),
    ).fetchone()
    if row is None:
        return None
    email_id = row["id"]
    for att in mail.attachments:
        conn.execute(
            "INSERT INTO attachments (user_id, email_id, filename, content_type, text) VALUES (%s,%s,%s,%s,%s)",
            (user_id, email_id, att.filename, att.content_type, att.text),
        )
    return email_id


def insert_chunks(
    conn: psycopg.Connection, user_id: str, email_id: int, chunks: list[Chunk], vectors: np.ndarray
) -> None:
    with conn.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO chunks (user_id, email_id, chunk_index, attachment_filename, content, embedding)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            [
                (user_id, email_id, c.chunk_index, c.attachment_filename, c.content, vec)
                for c, vec in zip(chunks, vectors, strict=True)
            ],
        )


def log_query(user_id: str, question: str, timings: dict, n_context: int, llm_model: str) -> None:
    with connect(user_id) as conn:
        conn.execute(
            "INSERT INTO query_log (user_id, question, timings_ms, n_context, llm_model) VALUES (%s,%s,%s,%s,%s)",
            (user_id, question, json.dumps(timings), n_context, llm_model),
        )


# ---------------------------------------------------------------- reads


@dataclass
class SearchFilters:
    """Structured constraints extracted from the question (all optional)."""

    sender: str | None = None  # matched against sender name/email (case-insensitive)
    date_from: datetime | None = None
    date_to: datetime | None = None

    def sql(self) -> tuple[str, list]:
        """Return an ``AND ...`` SQL fragment and its parameters (never string-interpolated)."""
        clauses, params = [], []
        if self.sender:
            clauses.append("(e.sender_name ILIKE %s OR e.sender_email ILIKE %s)")
            params += [f"%{self.sender}%"] * 2
        if self.date_from:
            clauses.append("e.sent_at >= %s")
            params.append(self.date_from)
        if self.date_to:
            clauses.append("e.sent_at < %s")
            params.append(self.date_to)
        return "".join(f" AND {c}" for c in clauses), params


def count_matching_emails(conn: psycopg.Connection, user_id: str, filters: SearchFilters) -> int:
    where, params = filters.sql()
    return conn.execute(
        f"SELECT count(*) AS n FROM emails e WHERE e.user_id = %s{where}", [user_id, *params]
    ).fetchone()["n"]


_SELECT_CHUNK = """
    c.id AS chunk_id, c.email_id, c.content, c.attachment_filename,
    e.subject, e.sender_name, e.sender_email, e.recipients, e.sent_at, e.link
"""


def _row_to_chunk(row: dict, score: float) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=row["chunk_id"], email_id=row["email_id"], content=row["content"],
        subject=row["subject"], sender_name=row["sender_name"], sender_email=row["sender_email"],
        recipients=list(row["recipients"] or []), sent_at=row["sent_at"], link=row["link"],
        attachment_filename=row["attachment_filename"], score=score,
    )


def vector_search(
    conn: psycopg.Connection, user_id: str, query_vec: np.ndarray, filters: SearchFilters, limit: int
) -> list[RetrievedChunk]:
    where, params = filters.sql()
    rows = conn.execute(
        f"""
        SELECT {_SELECT_CHUNK}, 1 - (c.embedding <=> %s) AS similarity
        FROM chunks c JOIN emails e ON e.id = c.email_id
        WHERE c.user_id = %s{where}
        ORDER BY c.embedding <=> %s
        LIMIT %s
        """,
        [query_vec, user_id, *params, query_vec, limit],
    ).fetchall()
    return [_row_to_chunk(r, float(r["similarity"])) for r in rows]


def keyword_search(
    conn: psycopg.Connection, user_id: str, query_text: str, filters: SearchFilters, limit: int
) -> list[RetrievedChunk]:
    """Full-text search. Terms are OR-ed: a natural-language question rarely
    has *all* its words in one email, so AND semantics would return nothing."""
    where, params = filters.sql()
    rows = conn.execute(
        f"""
        WITH q AS (
            SELECT replace(plainto_tsquery('english', %s)::text, ' & ', ' | ')::tsquery AS query
        )
        SELECT {_SELECT_CHUNK}, ts_rank_cd(c.tsv, q.query) AS rank
        FROM chunks c JOIN emails e ON e.id = c.email_id, q
        WHERE c.user_id = %s AND q.query IS NOT NULL AND c.tsv @@ q.query{where}
        ORDER BY rank DESC
        LIMIT %s
        """,
        [query_text, user_id, *params, limit],
    ).fetchall()
    return [_row_to_chunk(r, float(r["rank"])) for r in rows]


def stats(user_id: str | None = None) -> list[dict]:
    """Per-user counts. Without ``user_id`` this is an admin view of all users."""
    query = """
        SELECT u.user_id,
               (SELECT count(*) FROM emails e WHERE e.user_id = u.user_id) AS emails,
               (SELECT count(*) FROM attachments a WHERE a.user_id = u.user_id) AS attachments,
               (SELECT count(*) FROM chunks c WHERE c.user_id = u.user_id) AS chunks,
               (SELECT min(sent_at) FROM emails e WHERE e.user_id = u.user_id) AS first,
               (SELECT max(sent_at) FROM emails e WHERE e.user_id = u.user_id) AS last
        FROM users u
        WHERE %s::text IS NULL OR u.user_id = %s
        ORDER BY u.user_id
    """
    with connect_admin() as conn:
        return conn.execute(query, (user_id, user_id)).fetchall()


def get_email(user_id: str, email_id: int) -> dict | None:
    with connect(user_id) as conn:
        row = conn.execute(
            "SELECT * FROM emails WHERE user_id = %s AND id = %s", (user_id, email_id)
        ).fetchone()
        if row:
            row["attachments"] = conn.execute(
                "SELECT filename, content_type FROM attachments WHERE email_id = %s", (email_id,)
            ).fetchall()
        return row
