"""
loops.py - decide which open tabs are "open loops" (unfinished things) and how to nudge about them.

Pure Python, no I/O: db.py stores tabs and reminders, this module only classifies and words things.

A tab is classified by URL + title into a kind. Each kind has a priority and an idle threshold:
after that long without looking at the tab (or since it was parked) it becomes worth a nudge.
These are deliberately simple, explainable rules; the agent adds judgment on top (it can read the
loop's context and schedule its own reminders with `remind_me`).
"""
from __future__ import annotations

import re
import time
from urllib.parse import urlparse

from privacy import redact_url

DAY = 86_400

#: kind -> (English label, emoji, priority 0-3, idle seconds before a nudge; None = never nudge on its own)
KINDS: dict[str, tuple[str, str, int, int | None]] = {
    "course":      ("course / certification", "🎓", 3, 1 * DAY),
    "shopping":    ("purchase", "🛒", 3, 1 * DAY),
    "application": ("form / application", "📝", 3, 1 * DAY),
    "work":        ("work", "🛠", 2, 2 * DAY),
    "reading":     ("reading", "📖", 1, 3 * DAY),
    "video":       ("video", "▶️", 1, 3 * DAY),
    "other":       ("other", "🔖", 0, None),
}
_LABELS_ES = {"course": "curso / certificación", "shopping": "compra", "application": "formulario / postulación",
              "work": "trabajo", "reading": "lectura", "video": "video", "other": "otro"}

#: Low-stakes loops nobody touched for this long are archived: out of the list, no more nudges.
ARCHIVE_KINDS = ("reading", "video", "other")
ARCHIVE_AFTER = 30 * DAY
#: Rule-based tab nudges per day (reminders the user asked for are always delivered). Beyond it: one digest.
DAILY_TAB_NUDGES = 3


def lang_of(value: str | None) -> str:
    """'es', 'es-CO', 'es_419' -> 'es'; anything else -> 'en' (the default)."""
    return "es" if str(value or "").lower().startswith("es") else "en"


def kind_label(kind: str, lang: str = "en") -> str:
    kind = kind if kind in KINDS else "other"
    return _LABELS_ES[kind] if lang == "es" else KINDS[kind][0]


def is_archivable(loop: dict, now: float) -> bool:
    return (loop.get("kind") or "other") in ARCHIVE_KINDS and now - idle_since(loop) >= ARCHIVE_AFTER

_RULES: list[tuple[str, re.Pattern, re.Pattern | None]] = [
    # (kind, URL pattern, title pattern)
    ("shopping", re.compile(r"/(cart|checkout|carrito|basket|bag|cesta|pago)\b|amazon\.|mercadolibre\.|mercadolivre\."
                            r"|aliexpress\.|ebay\.|temu\.|shein\.|etsy\.|falabella\.|exito\.com|alkosto\.|"
                            r"myshopify\.com|bestbuy\.|walmart\.", re.I),
     re.compile(r"\b(carrito|cart|checkout|comprar|pedido|order|tienda|shop)\b", re.I)),
    ("course", re.compile(r"coursera\.org|udemy\.com|edx\.org|platzi\.com|credly\.com|graphacademy\.|"
                          r"skillbuilder\.aws|learn\.microsoft\.com/.*/training|cloudskillsboost|freecodecamp\.|"
                          r"linkedin\.com/learning|pluralsight\.|khanacademy\.|/course|/learn/|/certification", re.I),
     re.compile(r"\b(certif\w*|curso|course|lesson|lecci[oó]n|m[oó]dulo|module|exam|quiz|bootcamp)\b", re.I)),
    ("application", re.compile(r"/(apply|application|signup|sign-up|register|registro|inscripci)|forms\.gle|"
                               r"docs\.google\.com/forms|typeform\.com|greenhouse\.io|lever\.co|"
                               r"linkedin\.com/jobs|workday|devpost\.com/.*/(register|submit)", re.I),
     re.compile(r"\b(apply|postula\w*|formulario|application|inscripci[oó]n|registro)\b", re.I)),
    ("video", re.compile(r"youtube\.com/watch|youtu\.be/|vimeo\.com/\d|twitch\.tv/videos", re.I), None),
    ("reading", re.compile(r"medium\.com|substack\.com|arxiv\.org|dev\.to|wikipedia\.org|/blog/|\.pdf($|\?)|"
                           r"news\.ycombinator|nytimes\.|eltiempo\.|elespectador\.", re.I), None),
    ("work", re.compile(r"github\.com|gitlab\.|stackoverflow\.com|/docs?/|docs\.|notion\.so|figma\.com|"
                        r"atlassian\.net|linear\.app|localhost|127\.0\.0\.1|console\.|vercel\.com", re.I), None),
]

#: Never saved or nudged: browser chrome, new-tab pages, extension pages.
_SKIP = re.compile(r"^(chrome|edge|brave|about|chrome-extension|moz-extension|devtools|view-source|data|blob|javascript):", re.I)


def is_trackable(url: str) -> bool:
    return bool(url) and not _SKIP.match(url) and urlparse(url).scheme in ("http", "https", "file")


def domain_of(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def normalize_url(url: str) -> str:
    """Drop the #fragment (the same page at two anchors is one tab) and redact secret query values."""
    return redact_url(url.split("#", 1)[0])


def classify(url: str, title: str = "") -> str:
    for kind, url_re, title_re in _RULES:
        if url_re.search(url) or (title_re is not None and title_re.search(title or "")):
            return kind
    return "other"


def human_age(seconds: float, lang: str = "en") -> str:
    seconds = max(0, int(seconds))
    if seconds < 3600:
        return f"{max(1, seconds // 60)} min"
    if seconds < DAY:
        h = seconds // 3600
        return f"{h} {'hora' if lang == 'es' else 'hour'}" + ("s" if h != 1 else "")
    d = seconds // DAY
    return f"{d} {'día' if lang == 'es' else 'day'}" + ("s" if d != 1 else "")


def _short(text: str, n: int = 70) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"


def idle_since(loop: dict) -> int:
    """When the user last actually looked at the tab. Parking (save & close) is not looking at it."""
    return int(loop.get("last_access") or loop.get("parked_at") or loop.get("first_seen") or 0)


_TEMPLATES = {
    "en": {
        "course": "Don't forget «{title}»: you haven't touched it in {age}.",
        "shopping": "You left a purchase open on {domain} {age} ago. Finish it or drop it?",
        "application": "You left «{title}» half done {age} ago.",
        "work": "«{title}» is still pending ({age}).",
        "reading": "Still to read: «{title}» ({age}).",
        "video": "Still to watch: «{title}» ({age}).",
        "other": "«{title}» is still saved ({age}).",
        "searched": " You got there searching \"{term}\".",
        "downloaded": " You downloaded {file} from it.",
        "tab_title": "{emoji} Pending",
        "reminder_title": "⏰ Reminder",
        "digest_title": "📌 {n} things pending",
        "digest": "{summary}. Open the list to decide what to do with them.",
    },
    "es": {
        "course": "No te olvides de «{title}»: no lo tocas hace {age}.",
        "shopping": "Tenías una compra abierta en {domain} hace {age}. ¿La terminas o la descartas?",
        "application": "Dejaste a medias «{title}» hace {age}.",
        "work": "«{title}» sigue pendiente ({age}).",
        "reading": "Pendiente de leer: «{title}» ({age}).",
        "video": "Pendiente de ver: «{title}» ({age}).",
        "other": "«{title}» sigue guardado ({age}).",
        "searched": " Llegaste buscando \"{term}\".",
        "downloaded": " Desde ahí bajaste {file}.",
        "tab_title": "{emoji} Pendiente",
        "reminder_title": "⏰ Recordatorio",
        "digest_title": "📌 {n} pendientes",
        "digest": "{summary}. Abre la lista para decidir qué hacer con ellos.",
    },
}


def msg(key: str, lang: str = "en", **kw) -> str:
    return _TEMPLATES[lang_of(lang)][key].format(**kw)


def nudge_text(loop: dict, now: float | None = None, lang: str = "en") -> str:
    now = time.time() if now is None else now
    lang = lang_of(lang)
    kind = loop.get("kind") if loop.get("kind") in KINDS else "other"
    text = msg(kind, lang, title=_short(loop.get("title") or loop.get("url", "")), domain=loop.get("domain", ""),
               age=human_age(now - idle_since(loop), lang))
    ctx = loop.get("context") or {}
    if ctx.get("searched_for"):
        text += msg("searched", lang, term=ctx["searched_for"][0])
    if ctx.get("downloads"):
        text += msg("downloaded", lang, file=ctx["downloads"][0])
    return text


def digest_summary(kinds: list[str], lang: str = "en") -> str:
    counts: dict[str, int] = {}
    for k in kinds:
        counts[k] = counts.get(k, 0) + 1
    order = sorted(counts, key=lambda k: -KINDS.get(k, KINDS["other"])[2])
    return ", ".join(f"{KINDS.get(k, KINDS['other'])[1]} {counts[k]} {kind_label(k, lang)}" for k in order)


def is_due(loop: dict, now: float | None = None, renudge_after: int = 20 * 3600) -> bool:
    """Should this loop produce a nudge right now (rule-based, no reminder involved)?"""
    now = time.time() if now is None else now
    if loop.get("status") not in ("open", "parked") or is_archivable(loop, now):
        return False
    threshold = KINDS.get(loop.get("kind", "other"), KINDS["other"])[3]
    if threshold is None:
        return False
    if (loop.get("snooze_until") or 0) > now:
        return False
    if (loop.get("last_nudged") or 0) > now - renudge_after:
        return False
    return now - idle_since(loop) >= threshold


def priority(loop: dict) -> int:
    return KINDS.get(loop.get("kind", "other"), KINDS["other"])[2]
