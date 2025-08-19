"""Extract likely subscription/service domains from Gmail message headers."""
from __future__ import annotations

import re
from email.utils import getaddresses
from typing import Iterable, List, Mapping, MutableSet, Sequence, Set
from urllib.parse import urlparse

import tldextract

# Create a single extractor instance. Disable cache and network updates to
# avoid race conditions or external downloads under concurrency.
# This uses the packaged PSL snapshot shipped with tldextract.
EXTRACTOR = tldextract.TLDExtract(cache_dir=False, suffix_list_urls=None)

# Common ESP/system domains that often send on behalf of others
DEFAULT_EXCLUDE_DOMAINS: Set[str] = {
    "gmail.com",
    "google.com",
    "amazonses.com",
    "sendgrid.net",
    "sendgrid.me",
    "mailgun.org",
    "mailgun.net",
    "sparkpostmail.com",
    "mandrillapp.com",
    "mailchimpapp.net",
    "cmail20.com",
    "rsgsv.net",
    "sfmc-email.com",
    "acemsrvr.com",
    "mxrecord.io",
}

# Regex to pick URLs inside List-Unsubscribe or similar headers
ANGLE_BRACKET_URL = re.compile(r"<([^>]+)>")


def registrable_domain(hostname: str) -> str | None:
    if not hostname:
        return None
    # Normalize and extract the registrable domain via public suffix list
    host = hostname.strip().lower()
    if host.startswith("[") and host.endswith("]"):
        return None  # IP-literal
    ext = EXTRACTOR(host)
    if not ext.suffix:
        return host if "." in host else None
    if not ext.domain:
        return None
    return f"{ext.domain}.{ext.suffix}"


def domains_from_email_addresses(value: str) -> Set[str]:
    domains: Set[str] = set()
    for _, addr in getaddresses([value]):
        if not addr or "@" not in addr:
            continue
        host = addr.rsplit("@", 1)[-1].strip().lower()
        rd = registrable_domain(host)
        if rd:
            domains.add(rd)
    return domains


def domains_from_urls(value: str) -> Set[str]:
    # Extract angle-bracketed URLs and any bare URLs
    candidates: Set[str] = set()
    for m in ANGLE_BRACKET_URL.finditer(value):
        candidates.add(m.group(1))
    # Also split by commas per RFC for List-Unsubscribe
    for part in value.split(","):
        part = part.strip().strip("<>")
        if part:
            candidates.add(part)

    domains: Set[str] = set()
    for url in candidates:
        if not (url.startswith("http://") or url.startswith("https://")):
            # Some values can be "mailto:..."; ignore
            continue
        try:
            host = urlparse(url).hostname or ""
        except Exception:
            host = ""
        rd = registrable_domain(host)
        if rd:
            domains.add(rd)
    return domains


HEADER_FIELDS: Sequence[str] = (
    "From",
    "Sender",
    "Reply-To",
    "Return-Path",
    "List-Id",
    "List-Unsubscribe",
)


def extract_domains_from_headers(headers: Sequence[Mapping[str, str]], include_esp: bool = False) -> Set[str]:
    """Extract registrable domains from a list of message headers.

    Args:
        headers: Sequence of {"name": ..., "value": ...} header dicts from Gmail metadata.
        include_esp: If False, filters out common ESP/system domains.
    """
    domains: Set[str] = set()

    # Map headers for convenience (Gmail returns duplicates sometimes; join with commas)
    hv: dict[str, str] = {}
    for h in headers:
        name = h.get("name", "").strip()
        val = h.get("value", "").strip()
        if not name:
            continue
        key = name.title()
        hv[key] = f"{hv[key]}\n{val}" if key in hv else val

    # From-like headers
    for field in ("From", "Sender", "Reply-To", "Return-Path"):
        if field in hv:
            domains |= domains_from_email_addresses(hv[field])

    # List headers
    if "List-Id" in hv:
        # Format: "List Name <list.example.com>" or just "list.example.com"
        # Extract tokens and reduce to registrable domain(s)
        tokens = re.split(r"[<>\s]", hv["List-Id"])  # split around brackets/space
        for tok in tokens:
            tok = tok.strip().strip("<>").strip()
            if not tok or "@" in tok:
                # Some list-ids can be email-like; skip here
                host = None
            else:
                host = tok
            if host:
                rd = registrable_domain(host)
                if rd:
                    domains.add(rd)

    if "List-Unsubscribe" in hv:
        domains |= domains_from_urls(hv["List-Unsubscribe"])  # capture provider domains too

    if not include_esp:
        domains = {d for d in domains if d not in DEFAULT_EXCLUDE_DOMAINS}

    return domains


def extract_services_from_messages(messages: Iterable[Mapping[str, object]], include_esp: bool = False) -> List[str]:
    """Given Gmail message metadata objects, return sorted unique domains."""
    all_domains: Set[str] = set()
    for msg in messages:
        payload = msg.get("payload") if isinstance(msg, dict) else None
        headers = []
        if isinstance(payload, dict):
            headers = payload.get("headers") or []  # type: ignore[assignment]
        if headers:
            all_domains |= extract_domains_from_headers(headers, include_esp=include_esp)
    return sorted(all_domains)
