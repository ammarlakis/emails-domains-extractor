"""Gmail OAuth and service builder.

Place your OAuth client JSON as `credentials.json` in the project root.
The first run will open a browser for consent and create `token.json`.
"""
from __future__ import annotations

from pathlib import Path
from typing import Sequence

from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

# Default readonly scope
SCOPES: Sequence[str] = ("https://www.googleapis.com/auth/gmail.readonly",)


def get_gmail_service(
    scopes: Sequence[str] = SCOPES,
    credentials_path: str | Path = "credentials.json",
    token_path: str | Path = "token.json",
):
    """Return an authenticated Gmail API service client.

    Args:
        scopes: OAuth scopes to request.
        credentials_path: Path to the OAuth client JSON (downloaded from GCP console).
        token_path: Path to store the user's access/refresh token.
    """
    credentials_path = Path(credentials_path)
    token_path = Path(token_path)

    creds: Credentials | None = None
    if token_path.exists():
        creds = Credentials.from_authorized_user_file(str(token_path), scopes)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())  # type: ignore[name-defined]
            except Exception:
                creds = None
        if not creds:
            flow = InstalledAppFlow.from_client_secrets_file(str(credentials_path), list(scopes))
            creds = flow.run_local_server(port=0)
        token_path.write_text(creds.to_json())

    service = build("gmail", "v1", credentials=creds, cache_discovery=False)
    return service

# Lazy import for refresh to avoid global dependency unless needed
from google.auth.transport.requests import Request  # noqa: E402
