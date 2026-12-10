"""
privacy.py - security & privacy firewall between your browsing data and AI agents.

Defense in depth across two boundaries:
  1. Ingestion (`redact_url`, `is_blocked_url`): strips secret query parameters / OAuth fragments
     and skips sensitive domains (password managers, banking, private LANs, plus user-configured
     blocked domains) before anything is written to Relate.
  2. Agent output (`sanitize_for_agent`): runs on EVERY MCP tool response (including `run_cypher`)
     before it leaves the machine to Claude / Cursor / traces:
       * masks local OS home directory paths (`/Users/alex/...` -> `~/...`)
       * redacts leaked API keys, tokens, JWTs (`sk-...`, `ghp_...`, `AKIA...`, `AIza...`, `eyJ...`)
       * redacts email addresses in titles/queries/notes (`[REDACTED_EMAIL]`)
       * strips invisible zero-width & BiDi override characters used in hidden prompt-injection
       * masks any URL/domain on the blocklist even if it was already stored in an older `.rl`.

User-configurable policy lives in `~/.browsergraph/privacy.json` (or `$ORGAN_PRIVACY_CONFIG`).
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

REDACTED = "REDACTED"
REDACTED_SECRET = "[REDACTED_SECRET]"
REDACTED_EMAIL = "[REDACTED_EMAIL]"
REDACTED_BLOCKED = "[BLOCKED_PRIVATE_SITE]"

_SECRET_KEYS = re.compile(
    r"^(access_?token|id_?token|refresh_?token|token|auth|authorization|code|state|nonce|ticket|"
    r"key|api_?key|apikey|secret|client_secret|password|passwd|pwd|pass|otp|pin|"
    r"session|sessionid|session_id|sid|jwt|sig|signature|hash|"
    r"x-amz-[a-z-]+|x-goog-[a-z-]+|awsaccesskeyid|googleaccessid|expires|policy|key-pair-id)$",
    re.IGNORECASE,
)

# High-risk domains excluded by default (users can add/remove via `cli.py privacy`).
DEFAULT_BLOCKED_DOMAINS: frozenset[str] = frozenset({
    # Password managers & vaults
    "1password.com",
    "bitwarden.com",
    "lastpass.com",
    "dashlane.com",
    "keepersecurity.com",
    "nordpass.com",
    # Banking & payment portals
    "paypal.com",
    "wise.com",
    "chase.com",
    "bankofamerica.com",
    "wellsfargo.com",
    "citibank.com",
    "bancolombia.com",
    "davivienda.com",
    "bbva.com",
    "santander.com",
    "nubank.com.br",
    "nu.com.co",
    "nequi.com.co",
    # Local / loopback hostnames
    "localhost",
    "127.0.0.1",
    "0.0.0.0",
})

# Secret patterns that can leak inside titles, URLs, search terms, or filenames.
_SECRET_VALUE_RE = re.compile(
    r"(?:"
    r"sk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}"          # OpenAI / Anthropic keys
    r"|gh[pousr]_[A-Za-z0-9]{20,}"                   # GitHub classic tokens
    r"|github_pat_[A-Za-z0-9_]{20,}"                 # GitHub fine-grained PAT
    r"|AKIA[0-9A-Z]{16}"                             # AWS access key ID
    r"|AIza[0-9A-Za-z_-]{30,}"                       # Google API key
    r"|xox[baprs]-[0-9A-Za-z-]{10,}"                 # Slack tokens
    r"|eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"  # JWT
    r"|(?:Bearer|Basic)\s+[A-Za-z0-9._~+/=-]{20,}"   # Authorization header values
    r")"
)

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")

# Zero-width & BiDi override characters often abused in hidden prompt-injection payloads.
_INVISIBLE_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]")

_DEFAULT_POLICY = {
    "use_default_blocklist": True,
    "blocked_domains": [],
    "redact_emails": True,
    "mask_home_path": True,
}


def policy_path() -> Path:
    env = os.environ.get("ORGAN_PRIVACY_CONFIG")
    if env:
        return Path(env).expanduser()
    return Path.home() / ".browsergraph" / "privacy.json"


def load_policy(path: str | Path | None = None) -> dict[str, Any]:
    """Load user privacy policy (falls back cleanly to safe defaults)."""
    p = Path(path).expanduser() if path else policy_path()
    policy = dict(_DEFAULT_POLICY)
    policy["blocked_domains"] = []
    try:
        if p.is_file():
            raw = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                if isinstance(raw.get("use_default_blocklist"), bool):
                    policy["use_default_blocklist"] = raw["use_default_blocklist"]
                if isinstance(raw.get("blocked_domains"), list):
                    policy["blocked_domains"] = sorted({
                        _norm_domain(d) for d in raw["blocked_domains"] if _norm_domain(d)
                    })
                if isinstance(raw.get("redact_emails"), bool):
                    policy["redact_emails"] = raw["redact_emails"]
                if isinstance(raw.get("mask_home_path"), bool):
                    policy["mask_home_path"] = raw["mask_home_path"]
    except (OSError, json.JSONDecodeError):
        pass
    return policy


def save_policy(policy: dict[str, Any], path: str | Path | None = None) -> Path:
    p = Path(path).expanduser() if path else policy_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    clean = {
        "use_default_blocklist": bool(policy.get("use_default_blocklist", True)),
        "blocked_domains": sorted({_norm_domain(d) for d in policy.get("blocked_domains", []) if _norm_domain(d)}),
        "redact_emails": bool(policy.get("redact_emails", True)),
        "mask_home_path": bool(policy.get("mask_home_path", True)),
    }
    p.write_text(json.dumps(clean, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return p


def _norm_domain(domain: str | None) -> str:
    d = (domain or "").strip().lower()
    if "://" in d:
        d = (urlsplit(d).hostname or "").lower()
    d = d.strip(".")
    return d[4:] if d.startswith("www.") else d


def _is_private_host(host: str) -> bool:
    if not host:
        return False
    if host == "localhost" or host.endswith((".local", ".internal", ".lan", ".home")):
        return True
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_private or ip.is_loopback or ip.is_link_local
    except ValueError:
        return False


def effective_blocked_domains(policy: dict[str, Any] | None = None) -> set[str]:
    pol = policy if policy is not None else load_policy()
    blocked = set(pol.get("blocked_domains", []))
    if pol.get("use_default_blocklist", True):
        blocked |= DEFAULT_BLOCKED_DOMAINS
    return blocked


def is_blocked_domain(domain: str | None, policy: dict[str, Any] | None = None) -> bool:
    """Return True if `domain` (or a parent domain) is private/LAN or on the blocklist."""
    host = _norm_domain(domain)
    if not host:
        return False
    pol = policy if policy is not None else load_policy()
    if pol.get("use_default_blocklist", True) and _is_private_host(host):
        return True
    blocked = effective_blocked_domains(pol)
    return any(host == b or host.endswith("." + b) for b in blocked)


def is_blocked_url(url: str | None, policy: dict[str, Any] | None = None) -> bool:
    if not url:
        return False
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return False
    return is_blocked_domain(host, policy)


def redact_url(url: str | None) -> str:
    """Return `url` with secret-looking query values replaced and any #fragment tokens dropped."""
    if not url or ("?" not in url and "#" not in url):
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


def sanitize_text(text: str, policy: dict[str, Any] | None = None) -> str:
    """Scrub secrets, hidden prompt-injection chars, emails, and local home paths from text."""
    if not text:
        return text
    pol = policy if policy is not None else load_policy()
    out = _INVISIBLE_RE.sub("", text)
    if out.startswith(("http://", "https://")):
        if is_blocked_url(out, pol):
            return REDACTED_BLOCKED
        out = redact_url(out)
    out = _SECRET_VALUE_RE.sub(REDACTED_SECRET, out)
    if pol.get("redact_emails", True):
        out = _EMAIL_RE.sub(REDACTED_EMAIL, out)
    if pol.get("mask_home_path", True):
        home = str(Path.home())
        if home and home != "/" and home in out:
            out = out.replace(home, "~")
    return out


def sanitize_for_agent(obj: Any, policy: dict[str, Any] | None = None) -> Any:
    """Recursively sanitize any MCP tool payload before sending it to an LLM agent."""
    pol = policy if policy is not None else load_policy()
    if isinstance(obj, str):
        return sanitize_text(obj, pol)
    if isinstance(obj, list):
        return [sanitize_for_agent(item, pol) for item in obj]
    if isinstance(obj, dict):
        # If this dict represents a page/file/domain on the blocklist, mask its identifying fields.
        url_val = obj.get("url") or obj.get("download_url")
        dom_val = obj.get("domain")
        if (isinstance(url_val, str) and is_blocked_url(url_val, pol)) or (
            isinstance(dom_val, str) and is_blocked_domain(dom_val, pol)
        ):
            masked = {}
            for k, v in obj.items():
                if k in ("url", "download_url", "title", "domain", "path", "filename"):
                    masked[k] = REDACTED_BLOCKED
                else:
                    masked[k] = sanitize_for_agent(v, pol)
            return masked
        return {k: sanitize_for_agent(v, pol) for k, v in obj.items()}
    return obj


#: Hard cap for the text of an AI thread saved by the extension (opt-in, only when the user presses Save).
MAX_SNAPSHOT_BYTES = 8192
_SNAPSHOT_HEAD_BYTES = 2048


def _cut_bytes(text: str, n: int, *, tail: bool = False) -> str:
    raw = text.encode("utf-8")
    return (raw[-n:].decode("utf-8", errors="ignore") if tail else raw[:n].decode("utf-8", errors="ignore"))


def sanitize_snapshot(text: str, max_bytes: int = MAX_SNAPSHOT_BYTES,
                      policy: dict[str, Any] | None = None) -> tuple[str, bool]:
    """Clean the visible text of a page before it is stored: hidden characters, secrets, emails and
    home paths go first, then it is cut to `max_bytes` (the opening + the latest part of a long thread).
    Returns (text, was_truncated). Best effort: regexes cannot find every kind of personal data."""
    pol = policy if policy is not None else load_policy()
    out = _INVISIBLE_RE.sub("", text or "")
    out = _SECRET_VALUE_RE.sub(REDACTED_SECRET, out)
    if pol.get("redact_emails", True):
        out = _EMAIL_RE.sub(REDACTED_EMAIL, out)
    if pol.get("mask_home_path", True):
        home = str(Path.home())
        if home and home != "/" and home in out:
            out = out.replace(home, "~")
    out = re.sub(r"[ \t]+", " ", out)
    out = re.sub(r"\n\s*\n+", "\n\n", out).strip()
    if len(out.encode("utf-8")) <= max_bytes:
        return out, False
    head = _cut_bytes(out, _SNAPSHOT_HEAD_BYTES).rstrip()
    tail = _cut_bytes(out, max_bytes - _SNAPSHOT_HEAD_BYTES - 8, tail=True).lstrip()
    return f"{head}\n[...]\n{tail}", True
