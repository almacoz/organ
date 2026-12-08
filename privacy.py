"""
privacy.py - keep secrets out of the graph.

URLs carry credentials surprisingly often: OAuth `?code=` callbacks, password-reset and magic-link tokens,
signed S3 / GCS download links, `?api_key=` dashboards. Everything stored in the graph can end up in an
agent's context, so query parameters that look like secrets are replaced with `REDACTED` before any URL is
stored (history sync and saved tabs alike). Parameter names are kept so the URL still reads sensibly.
"""
from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

_SECRET_KEYS = re.compile(
    r"^(access_?token|id_?token|refresh_?token|token|auth|authorization|code|state|nonce|ticket|"
    r"key|api_?key|apikey|secret|client_secret|password|passwd|pwd|pass|otp|pin|"
    r"session|sessionid|session_id|sid|jwt|sig|signature|hash|"
    r"x-amz-[a-z-]+|x-goog-[a-z-]+|awsaccesskeyid|googleaccessid|expires|policy|key-pair-id)$",
    re.IGNORECASE,
)
REDACTED = "REDACTED"


def redact_url(url: str | None) -> str:
    """Return `url` with secret-looking query values replaced and any #fragment tokens dropped."""
    if not url or "?" not in url and "#" not in url:
        return url or ""
    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    query = parts.query
    if query:
        pairs = parse_qsl(query, keep_blank_values=True)
        if any(_SECRET_KEYS.match(k) for k, _ in pairs):
            query = urlencode([(k, REDACTED if _SECRET_KEYS.match(k) else v) for k, v in pairs])
    fragment = parts.fragment
    # Implicit-flow OAuth puts tokens in the fragment: "#access_token=...".
    if fragment and "=" in fragment and any(_SECRET_KEYS.match(k) for k, _ in parse_qsl(fragment)):
        fragment = ""
    return urlunsplit((parts.scheme, parts.netloc, parts.path, query, fragment))
