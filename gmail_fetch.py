"""Utilities for fetching messages and metadata from Gmail."""
from __future__ import annotations

import time
from typing import Iterator, List, Optional

from googleapiclient.discovery import Resource
from googleapiclient.errors import HttpError


RETRY_STATUSES = {429, 500, 502, 503, 504}


def _execute_with_retries(callable_execute, retries: int = 5, backoff: float = 1.5):
    last_err = None
    for attempt in range(retries):
        try:
            return callable_execute()
        except HttpError as e:
            last_err = e
            status = getattr(e, "status_code", None) or getattr(getattr(e, "resp", None), "status", None)
            if status in RETRY_STATUSES:
                time.sleep(backoff * (2 ** attempt))
                continue
            raise
        except Exception as e:  # non-HTTP errors: do not retry aggressively
            last_err = e
            time.sleep(backoff * (2 ** attempt))
    # If we exhausted retries, re-raise
    assert last_err is not None
    raise last_err


def list_message_ids(
    service: Resource,
    user_id: str = "me",
    query: Optional[str] = None,
    label_ids: Optional[List[str]] = None,
    max_results: int = 0,
    include_spam_trash: bool = False,
    page_size: int = 500,
    retries: int = 5,
    backoff: float = 1.5,
) -> Iterator[str]:
    """Yield Gmail message IDs matching the query/labels.

    Args:
        service: Authenticated Gmail API service.
        user_id: Gmail user ID; use "me" for the authenticated user.
        query: Gmail search query string.
        label_ids: List of label IDs or names to filter.
        max_results: Maximum number of message IDs to yield (0 = no limit).
        include_spam_trash: Whether to include SPAM/TRASH.
        page_size: Max results per page (up to 500 allowed by API).
        retries: Number of retries per request.
        backoff: Base backoff multiplier for retries.
    """
    params = {
        "userId": user_id,
        "q": query or None,
        "includeSpamTrash": include_spam_trash,
    }
    if label_ids:
        params["labelIds"] = label_ids
    if page_size and page_size > 0:
        params["maxResults"] = min(500, int(page_size))

    yielded = 0
    page_token = None
    while True:
        if page_token:
            params["pageToken"] = page_token
        req = service.users().messages().list(
            **params,
            fields="nextPageToken,messages/id",
        )
        resp = _execute_with_retries(req.execute, retries=retries, backoff=backoff)
        for m in resp.get("messages", []) or []:
            yield m["id"]
            yielded += 1
            if max_results and yielded >= max_results:
                return
        page_token = resp.get("nextPageToken")
        if not page_token:
            return


def estimate_message_count(
    service: Resource,
    user_id: str = "me",
    query: Optional[str] = None,
    label_ids: Optional[List[str]] = None,
    include_spam_trash: bool = False,
    retries: int = 5,
    backoff: float = 1.5,
) -> int:
    """Return Gmail's approximate resultSizeEstimate for a query/labels.

    This does not enumerate messages and is safe to use for progress totals.
    """
    params = {
        "userId": user_id,
        "q": query or None,
        "includeSpamTrash": include_spam_trash,
        "maxResults": 1,
    }
    if label_ids:
        params["labelIds"] = label_ids

    req = service.users().messages().list(
        **params,
        fields="resultSizeEstimate",
    )
    resp = _execute_with_retries(req.execute, retries=retries, backoff=backoff)
    return int(resp.get("resultSizeEstimate", 0) or 0)


def get_message_metadata(
    service: Resource,
    msg_id: str,
    user_id: str = "me",
    retries: int = 5,
    backoff: float = 1.5,
    fields: str = "id,payload/headers(name,value)",
) -> dict:
    """Return message metadata (selected headers only) for a message ID."""
    req = (
        service.users()
        .messages()
        .get(
            userId=user_id,
            id=msg_id,
            format="metadata",
            metadataHeaders=[
                "From",
                "Sender",
                "Reply-To",
                "Return-Path",
                "List-Id",
                "List-Unsubscribe",
                "To",
                "Subject",
            ],
            fields=fields,
        )
    )
    return _execute_with_retries(req.execute, retries=retries, backoff=backoff)
