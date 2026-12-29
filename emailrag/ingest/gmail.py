"""Read emails directly from a Gmail account (read-only).

Setup (one time):
1. Google Cloud Console → create a project → enable the *Gmail API*.
2. OAuth consent screen → "External", add your account as a test user.
3. Credentials → *OAuth client ID* → "Desktop app" → download JSON as
   ``secrets/credentials.json``.

The first run opens a browser for consent; the token is cached in
``secrets/token_<user>.json``. Only the ``gmail.readonly`` scope is requested.
All processing happens locally: Gmail is only the *source* of the data.
"""

from __future__ import annotations

import base64
import logging
from collections.abc import Iterator
from pathlib import Path

from ..config import PROJECT_ROOT
from ..models import Email
from .parsers import parse_bytes

log = logging.getLogger(__name__)

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
SECRETS_DIR = PROJECT_ROOT / "secrets"


def _credentials(user_id: str, credentials_file: Path):
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow

    token_file = SECRETS_DIR / f"token_{user_id}.json"
    creds = None
    if token_file.exists():
        creds = Credentials.from_authorized_user_file(str(token_file), SCOPES)
    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
    if not creds or not creds.valid:
        if not credentials_file.exists():
            raise FileNotFoundError(
                f"{credentials_file} not found – see the module docstring for Gmail API setup."
            )
        flow = InstalledAppFlow.from_client_secrets_file(str(credentials_file), SCOPES)
        creds = flow.run_local_server(port=0)
    SECRETS_DIR.mkdir(exist_ok=True)
    token_file.write_text(creds.to_json())
    token_file.chmod(0o600)
    return creds


def iter_gmail(
    user_id: str,
    query: str = "newer_than:365d",
    max_messages: int = 500,
    credentials_file: Path = SECRETS_DIR / "credentials.json",
) -> Iterator[Email]:
    """Yield emails matching a Gmail search ``query`` (same syntax as the Gmail search box)."""
    from googleapiclient.discovery import build

    service = build("gmail", "v1", credentials=_credentials(user_id, credentials_file), cache_discovery=False)
    messages = service.users().messages()

    fetched = 0
    page_token = None
    while fetched < max_messages:
        resp = messages.list(
            userId="me", q=query, pageToken=page_token, maxResults=min(100, max_messages - fetched)
        ).execute()
        for ref in resp.get("messages", []):
            raw = messages.get(userId="me", id=ref["id"], format="raw").execute()
            mail = parse_bytes(
                base64.urlsafe_b64decode(raw["raw"]),
                link=f"https://mail.google.com/mail/u/0/#all/{ref['id']}",
                source="gmail",
            )
            mail.thread_id = raw.get("threadId", mail.thread_id)
            fetched += 1
            yield mail
        page_token = resp.get("nextPageToken")
        if not page_token:
            break
    log.info("Fetched %d Gmail messages for %s", fetched, user_id)
