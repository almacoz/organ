"""
urlkey.py - one place that turns a browser URL into a graph key that Relate's unique index accepts.

Relate (1.6.0) rejects an indexed value above ~8164 bytes, and a single bad row aborts a whole batch.
So keys are capped at MAX_KEY_BYTES. URLs that fit are returned unchanged; longer ones become
`<head>#trunc=<sha256-12 of the full redacted URL>`. Google AI Mode threads (`udm=50`) keep their
`udm`, `mtid` and `mstk` parameters and only the query text is shortened.

The key is an identity, not a way to reopen the page: callers that must reopen it keep the exact URL
in a non-indexed property (`Tab.full_url`). Pure, no I/O. Shared by sync.py and db.py so a tab and the
history visit of the same URL land on the same Page.
"""
from __future__ import annotations

import hashlib
import re
from urllib.parse import parse_qsl, urlencode, urlsplit

from privacy import redact_url

MAX_KEY_BYTES = 4096
_PARTIAL_ESCAPE = re.compile(r"%[0-9A-Fa-f]?$")
_AI_MODE_KEYS = ("udm", "mtid", "mstk")


def _cut(text: str, n: int) -> str:
    """First n bytes of text, never splitting a UTF-8 character or a %XX escape."""
    head = text.encode("utf-8")[:n].decode("utf-8", errors="ignore")
    return _PARTIAL_ESCAPE.sub("", head)


def _ai_mode_key(u: str, budget: int) -> str | None:
    parts = urlsplit(u)
    host = (parts.hostname or "").lower()
    if not (host.startswith(("www.google.", "google.")) and parts.path == "/search"):
        return None
    pairs = parse_qsl(parts.query, keep_blank_values=True)
    first: dict[str, str] = {}
    for k, v in pairs:
        first.setdefault(k, v)
    if first.get("udm") != "50":
        return None
    base = f"{parts.scheme}://{parts.netloc}/search?" + urlencode([(k, first[k]) for k in _AI_MODE_KEYS if k in first])
    if len(base.encode("utf-8")) > budget:
        return None                         # mstk alone is too big: fall back to the generic cut
    room = budget - len(base.encode("utf-8")) - 1
    q = _cut(urlencode([("q", first["q"])]), room) if first.get("q") and room > 8 else ""
    return base + ("&" + q if q else "")


def shorten_url(url: str) -> str:
    """Redact secrets, then cap at MAX_KEY_BYTES (see module docstring)."""
    u = redact_url(url)
    raw = u.encode("utf-8")
    if len(raw) <= MAX_KEY_BYTES:
        return u
    suffix = "#trunc=" + hashlib.sha256(raw).hexdigest()[:12]
    budget = MAX_KEY_BYTES - len(suffix)
    return (_ai_mode_key(u, budget) or _cut(u, budget)) + suffix
