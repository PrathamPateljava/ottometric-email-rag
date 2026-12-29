"""Multi-user isolation tests (run against the real Postgres database).

Two throwaway users get one email each; then we try to reach the other
user's data in every way a bug or a malicious client might:
raw SQL without a WHERE clause, nearest-neighbour search using the other
user's own vector, writes and updates under the wrong user_id, reading the
``users`` table, and the HTTP API with missing/invalid/other users' tokens.

Skipped automatically when the database isn't reachable.
"""

from __future__ import annotations

from datetime import datetime, timezone

import numpy as np
import psycopg
import pytest

from emailrag import db
from emailrag.chunking import chunk_email
from emailrag.config import get_settings
from emailrag.models import Email

A, B = "iso-test-a", "iso-test-b"


def _db_available() -> bool:
    try:
        with psycopg.connect(get_settings().admin_database_url, connect_timeout=2) as conn:
            return conn.execute("SELECT to_regclass('chunks')").fetchone()[0] is not None
    except psycopg.OperationalError:
        return False


pytestmark = pytest.mark.skipif(not _db_available(), reason="Postgres with the emailrag schema not available")


def _vec(seed: int) -> np.ndarray:
    v = np.random.default_rng(seed).normal(size=get_settings().embedding_dim).astype(np.float32)
    return v / np.linalg.norm(v)


def _add_email(user: str, subject: str, seed: int) -> tuple[int, np.ndarray]:
    mail = Email(
        message_id=f"<{user}-{seed}@test>", sender_name="Sarah", sender_email="sarah@test.example",
        recipients=[f"{user}@test.example"], subject=subject, body=f"Secret body for {user}: Q4 budget.",
        sent_at=datetime(2026, 10, 1, tzinfo=timezone.utc),
    )
    vec = _vec(seed)
    with db.connect(user) as conn:
        email_id = db.insert_email(conn, user, mail)
        db.insert_chunks(conn, user, email_id, chunk_email(mail)[:1], np.array([vec]))
        conn.commit()
    return email_id, vec


@pytest.fixture(scope="module")
def users():
    db.init_schema()  # idempotent; makes sure policies/grants are current
    tokens = {A: db.create_user(A), B: db.create_user(B)}
    a_email, a_vec = _add_email(A, "A's Q4 budget", seed=1)
    b_email, b_vec = _add_email(B, "B's Q4 budget", seed=2)
    yield {"tokens": tokens, "a_email": a_email, "b_email": b_email, "a_vec": a_vec, "b_vec": b_vec}
    with db.connect_admin() as conn:
        conn.execute("DELETE FROM users WHERE user_id IN (%s, %s)", (A, B))  # cascades


# ---------------------------------------------------------------- database layer


def test_select_without_where_sees_only_own_rows(users):
    with db.connect(A) as conn:
        for table in ("emails", "chunks", "attachments"):
            owners = {r["user_id"] for r in conn.execute(f"SELECT user_id FROM {table}")}
            assert owners <= {A}, f"{table} leaked rows of {owners - {A}}"
        assert conn.execute("SELECT count(*) AS n FROM emails").fetchone()["n"] == 1


def test_nearest_neighbour_on_other_users_vector_returns_only_own(users):
    # Even a query *exactly equal* to B's embedding, with no user filter in
    # the SQL, must not surface B's chunk to A.
    with db.connect(A) as conn:
        rows = conn.execute(
            "SELECT user_id FROM chunks ORDER BY embedding <=> %s LIMIT 10", (users["b_vec"],)
        ).fetchall()
    assert rows and {r["user_id"] for r in rows} == {A}


def test_search_functions_scoped(users):
    with db.connect(A) as conn:
        hits = db.vector_search(conn, A, users["b_vec"], db.SearchFilters(), 10)
        hits += db.keyword_search(conn, A, "Q4 budget secret", db.SearchFilters(), 10)
    assert hits and {h.email_id for h in hits} == {users["a_email"]}


def test_spoofed_user_id_in_query_returns_nothing(users):
    # Application passes the wrong user_id (a bug): RLS still filters it out.
    with db.connect(A) as conn:
        hits = db.vector_search(conn, B, users["b_vec"], db.SearchFilters(), 10)
    assert hits == []


def test_get_other_users_email_by_id(users):
    assert db.get_email(A, users["b_email"]) is None
    assert db.get_email(B, users["b_email"]) is not None


def test_cannot_write_rows_for_another_user(users):
    with db.connect(A) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(
                "INSERT INTO query_log (user_id, question, timings_ms) VALUES (%s, 'x', '{}')", (B,)
            )


def test_cannot_update_or_delete_other_users_rows(users):
    with db.connect(A) as conn:
        upd = conn.execute("UPDATE emails SET subject = 'pwned' WHERE id = %s", (users["b_email"],))
        dele = conn.execute("DELETE FROM chunks WHERE user_id = %s", (B,))
        conn.commit()
    assert upd.rowcount == 0 and dele.rowcount == 0
    assert db.get_email(B, users["b_email"])["subject"] == "B's Q4 budget"


def test_unscoped_app_connection_sees_nothing(users):
    # Forgetting to set the user fails closed.
    with db.connect_unscoped() as conn:
        for table in ("emails", "chunks", "attachments", "query_log"):
            assert conn.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"] == 0


def test_app_role_cannot_read_users_or_bypass_rls(users):
    with db.connect(A) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("SELECT token_hash FROM users")
    with db.connect(A) as conn:
        role = conn.execute(
            "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user"
        ).fetchone()
        assert role == {"rolsuper": False, "rolbypassrls": False}


def test_invalid_user_ids_rejected():
    for bad in ("", "Robert'); DROP TABLE emails;--", "a" * 80, "UPPER"):
        with pytest.raises(ValueError):
            db.validate_user_id(bad)


def test_authenticate(users):
    assert db.authenticate(users["tokens"][A]) == A
    assert db.authenticate(users["tokens"][B]) == B
    assert db.authenticate("erag_not-a-real-token") is None
    assert db.authenticate("") is None


# ---------------------------------------------------------------- HTTP API


@pytest.fixture(scope="module")
def client():
    from fastapi.testclient import TestClient

    from emailrag.api import app

    return TestClient(app)  # no `with`: skips the model warm-up at startup


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def test_api_requires_token(users, client):
    assert client.get("/me").status_code == 401
    assert client.get("/me", headers=_auth("erag_wrong")).status_code == 401
    assert client.post("/ask", json={"question": "hi"}).status_code == 401


def test_api_identity_comes_from_token(users, client):
    r = client.get("/me", headers=_auth(users["tokens"][A]))
    assert r.status_code == 200 and r.json()["user_id"] == A


def test_api_cross_user_email_is_404(users, client):
    a_tok, b_tok = users["tokens"][A], users["tokens"][B]
    assert client.get(f"/emails/{users['b_email']}", headers=_auth(a_tok)).status_code == 404
    ok = client.get(f"/emails/{users['b_email']}", headers=_auth(b_tok))
    assert ok.status_code == 200 and ok.json()["subject"] == "B's Q4 budget"
