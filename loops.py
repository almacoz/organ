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
    "research":    ("AI research thread", "🔬", 2, None),   # never nudged on its own; suggest_resume covers it
    "other":       ("other", "🔖", 0, None),
}
_LABELS_ES = {"course": "curso / certificación", "shopping": "compra", "application": "formulario / postulación",
              "work": "trabajo", "reading": "lectura", "video": "video", "research": "hilo de investigación con IA", "other": "otro"}

#: Low-stakes loops nobody touched for this long are archived: out of the list, no more nudges.
ARCHIVE_KINDS = ("reading", "video", "research", "other")
ARCHIVE_AFTER = 30 * DAY
#: Rule-based tab nudges per day (reminders the user asked for are always delivered). Beyond it: one digest.
DAILY_TAB_NUDGES = 3


_SEARCH_PAGE = re.compile(r"(google|bing|duckduckgo|yahoo|yandex|ecosia|brave)\.[a-z.]+/(search|html)|[?&]q=|"
                          r"mail\.google\.|outlook\.(live|office)\.", re.I)
#: AI conversations worth keeping: Google AI Mode (udm=50), ChatGPT, Claude, Gemini, Perplexity threads.
_AI_THREAD = re.compile(
    r"google\.[a-z.]+/search\?(?:[^#]*&)?udm=50(?:[&#]|$)"
    r"|(?:^|//)(?:www\.)?chatgpt\.com/(?:g/[^/?#]+/)?c/[\w-]"
    r"|(?:^|//)chat\.openai\.com/c/[\w-]"
    r"|(?:^|//)claude\.ai/chat/[\w-]"
    r"|(?:^|//)gemini\.google\.com/(?:app|gem/[^/?#]+)/[\w-]"
    r"|(?:^|//)(?:www\.)?perplexity\.ai/search/[\w-]", re.I)


def is_ai_thread(url: str) -> bool:
    return bool(url) and bool(_AI_THREAD.search(url))


def is_search_page(url: str) -> bool:
    """A search-results page. An AI thread is research, not a search page, even on google.com/search."""
    return bool(_SEARCH_PAGE.search(url or "")) and not is_ai_thread(url)


_CART = re.compile(r"/(cart|checkout|carrito|basket|cesta|pago|payment)\b", re.I)


#: Pages that look like a course but aren't a task: videos and social feeds talk *about* courses,
#: badge / certificate pages mean it's already done.
_NOT_A_TASK = re.compile(r"google\.[a-z.]+/(url|aclk|imgres)|googleadservices\.|doubleclick\.|googlesyndication\.|"
                         r"(^|//)(www\.)?google\.[a-z.]+/?($|\?)|bing\.com/aclk|youtube\.|youtu\.be|vimeo\.|twitch\.|tiktok\.|linkedin\.com/(?!learning)|lnkd\.in|"
                         r"facebook\.|instagram\.|(^|//)(x|twitter)\.com|reddit\.|badgeclaimed|credly\.com/badges|"
                         r"/badges?/|/certificates?/|/verify", re.I)
_DONE_TITLE = re.compile(r"\b(badge claimed|certificate of completion|congratulations|felicitaciones|"
                         r"completado|completed)\b", re.I)
_GENERIC_TITLE = re.compile(r"^(home|inicio|dashboard|sign ?in|log ?in|iniciar sesi[oó]n|my courses|mis cursos|"
                            r"learn|courses?|cursos?|catalog|cat[aá]logo)$", re.I)
_TWO_LEVEL_TLDS = {"co", "com", "org", "net", "gov", "edu", "ac"}


def site_key(domain: str) -> str:
    """links.mckinsey.com and mckinsey.com are one site; keep 2 labels (3 for com.co / co.uk)."""
    parts = (domain or "").lower().removeprefix("www.").split(".")
    n = 3 if len(parts) >= 3 and parts[-2] in _TWO_LEVEL_TLDS and len(parts[-1]) == 2 else 2
    return ".".join(parts[-n:])


def _split_title(title: str) -> tuple[str, str]:
    """'(7) Neo4j GDS Certification | GraphAcademy' -> ('Neo4j GDS Certification', 'GraphAcademy')."""
    t = re.sub(r"^\(\d+\)\s*", "", (title or "").strip())
    m = re.match(r"^(.*\S)\s+[|·–—-]\s+([^|·–—]{2,40})$", t)
    return (m.group(1).strip(), m.group(2).strip()) if m else (t, "")


_PLATFORMS = ("youtube", "vimeo", "google", "linkedin", "facebook", "twitter", "reddit", "medium")
#: Trailing parts of course titles that name a tab of the course, not the course.
_SECTION = re.compile(r"\s+[-–|·]\s+(bandeja de entrada( del curso)?|course inbox|course introduction|introducci[oó]n"
                      r"( al curso)?|p[aá]gina principal|home|inicio|overview|resumen|dashboard|syllabus|temario|"
                      r"calificaciones|grades|progress|progreso|discussion forums?|foros?)$", re.I)


def site_name(titles: list[str], domain: str) -> str:
    """The name the site gives itself in its titles ('McKinsey Academy'), else a tidy domain."""
    counts: dict[str, int] = {}
    for t in titles:
        suffix = _split_title(t)[1]
        low = suffix.lower()
        if any(p in low for p in _PLATFORMS) and not any(p in domain.lower() for p in _PLATFORMS if p in low):
            continue                    # a page *embedding* a YouTube video isn't YouTube
        if suffix:
            counts[suffix] = counts.get(suffix, 0) + 1
    if counts:
        best = max(counts, key=counts.get)
        if counts[best] >= 2 or len(titles) == 1:
            return best
    return site_key(domain).split(".")[0].capitalize()


def headline(titles: list[str]) -> str:
    """The most specific page title in a group (not 'Home' / 'Sign in'), without the site suffix."""
    for t in titles:
        main = _split_title(t)[0]
        while _SECTION.search(main):
            main = _SECTION.sub("", main).strip()
        if main and not _GENERIC_TITLE.match(main) and main.lower() not in ("", "untitled"):
            return main
    return _split_title(titles[0])[0] if titles else ""


#: Open tabs that are part of how you use the browser, not something left unfinished.
_TAB_NOISE_URL = re.compile(
    r"(^|//)(www\.)?google\.[a-z.]+/?($|\?|#)|google\.[a-z.]+/(url|aclk|imgres)|googleadservices\.|doubleclick\.|"
    r"accounts\.google\.|(^|//)(127\.0\.0\.1|localhost):47811|/(login|signin|sign-in|signup|sign-up|auth|oauth)\b|"
    r"(^|//)(www\.)?linkedin\.com/(feed/?)?($|\?)|(^|//)(www\.)?(facebook|instagram|reddit)\.com/?($|\?)|"
    r"(^|//)(www\.)?(x|twitter)\.com/(home)?/?($|\?)|(^|//)(www\.)?youtube\.com/?($|\?)", re.I)
_TAB_NOISE_TITLE = re.compile(r"\b(sign ?in|log ?in|sign ?up|iniciar sesi[oó]n|registrarse|inicia sesi[oó]n)\b", re.I)


def is_tab_noise(tab: dict) -> bool:
    """Pinned tabs, searches, homepages, feeds and login screens never count as pending."""
    url, title = tab.get("url") or "", tab.get("title") or ""
    if is_ai_thread(url) or tab.get("kind") == "research":
        return bool(tab.get("pinned"))
    return bool(tab.get("pinned") or _SEARCH_PAGE.search(url) or _TAB_NOISE_URL.search(url)
                or _TAB_NOISE_TITLE.search(title))


def is_history_candidate(kind: str, url: str, title: str = "") -> bool:
    """Which history pages may be an unfinished task. Browsing a shop isn't one; a cart is."""
    if _SEARCH_PAGE.search(url) or _NOT_A_TASK.search(url) or _DONE_TITLE.search(title or ""):
        return False
    if kind == "shopping":
        return bool(_CART.search(url))
    return kind in ("course", "application")


def ask_priority_question(sites: list[str], lang: str = "en") -> str:
    names = ", ".join(sites[:-1]) + (f" {'y' if lang_of(lang) == 'es' else 'and'} " if len(sites) > 1 else "") + sites[-1]
    if lang_of(lang) == "es":
        return (f"Vi actividad reciente en {names}, pero no sé cuáles te importan. ¿Cuál estás haciendo ahora "
                "y tiene fecha límite? Te lo recuerdo.")
    return (f"I saw recent activity on {names}, but I don't know which ones matter. Which are you working on "
            "now, and does any have a deadline? I can remind you.")


def lang_of(value: str | None) -> str:
    """'es', 'es-CO', 'es_419' -> 'es'; anything else -> 'en' (the default)."""
    return "es" if str(value or "").lower().startswith("es") else "en"


_KIND_ALIASES = {
    "course": ("cert", "certif", "certification", "certifications", "certificacion", "certificaciones", "certificación",
               "courses", "curso", "cursos", "class", "clase", "learning", "study", "estudio", "exam", "examen"),
    "shopping": ("purchase", "purchases", "buy", "cart", "compra", "compras", "carrito", "tienda", "shop", "store"),
    "application": ("form", "forms", "formulario", "formularios", "job", "jobs", "apply", "postulacion",
                    "postulación", "postulaciones", "registro", "signup"),
    "work": ("trabajo", "dev", "code", "docs"),
    "reading": ("read", "article", "articles", "lectura", "leer", "articulo", "paper", "papers"),
    "video": ("videos", "watch", "youtube", "ver"),
    "research": ("investigacion", "investigación", "ai", "ia", "thread", "hilo", "hilos", "chat", "conversation"),
}


def normalize_kind(kind: str | None) -> str:
    """Map what a model or user types ('certification', 'cursos', 'compras') to a known kind; '' if none."""
    k = str(kind or "").strip().lower()
    if not k or k in ("all", "any", "todo", "todos", "pending", "pendientes"):
        return ""
    if k in KINDS:
        return k
    for name, aliases in _KIND_ALIASES.items():
        if k in aliases or any(k.startswith(a) for a in aliases if len(a) >= 5):
            return name
    return ""          # unknown filter: better to show everything than nothing


def kind_label(kind: str, lang: str = "en") -> str:
    kind = kind if kind in KINDS else "other"
    return _LABELS_ES[kind] if lang == "es" else KINDS[kind][0]


def is_archivable(loop: dict, now: float) -> bool:
    return (loop.get("kind") or "other") in ARCHIVE_KINDS and now - idle_since(loop) >= ARCHIVE_AFTER

_RULES: list[tuple[str, re.Pattern, re.Pattern | None]] = [
    # (kind, URL pattern, title pattern). The AI-thread rule goes first and ignores titles: a thread
    # titled "curso de Python" is research, not a course.
    ("research", _AI_THREAD, None),
    ("shopping", re.compile(r"/(cart|checkout|carrito|basket|bag|cesta|pago)\b|amazon\.|mercadolibre\.|mercadolivre\."
                            r"|aliexpress\.|ebay\.|temu\.|shein\.|etsy\.|falabella\.|exito\.com|alkosto\.|"
                            r"myshopify\.com|bestbuy\.|walmart\.", re.I),
     re.compile(r"\b(carrito|cart|checkout|comprar|pedido|order|tienda|shop)\b", re.I)),
    ("course", re.compile(r"coursera\.org|udemy\.com|edx\.org|platzi\.com|credly\.com|graphacademy\.|"
                          r"skillbuilder\.aws|learn\.microsoft\.com/.*/training|cloudskillsboost|freecodecamp\.|"
                          r"linkedin\.com/learning|pluralsight\.|khanacademy\.|/course|/learn/|/certification|"
                          r"learn\.mongodb\.com|university\.|academy\.|\.academy|/academy|datacamp\.|"
                          r"trailhead\.salesforce|training\.", re.I),
     re.compile(r"\b(certif\w*|curso|course|lesson|lecci[oó]n|m[oó]dulo|module|exam|quiz|bootcamp|"
                r"academy|diplomado|capacitaci[oó]n|badge)\b", re.I)),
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
        "research": "Research thread «{title}» is still saved ({age}).",
        "other": "«{title}» is still saved ({age}).",
        "searched": " You got there searching \"{term}\".",
        "downloaded": " You downloaded {file} from it.",
        "tab_title": "{emoji} Pending",
        "reminder_title": "⏰ Reminder",
        "digest_title": "📌 {n} things pending",
        "digest": "{summary}. Open the list to decide what to do with them.",
        "threads_summary": "{n} pending items, but the graph links them into {t} threads + {s} standalone",
        "resume_item": "«{topic}»: worked on it {days}, last time {idle} ago. You left off at «{where}».",
        "resume_ask_one": "Want to pick up «{a}»?",
        "resume_ask_two": "Want to pick up «{a}» or «{b}»?",
        "resume_ask_many": "Want to pick up «{a}», «{b}» or «{c}»?",
        "resume_none": "Nothing to pick up: no topic you worked on and then left for a day or more.",
    },
    "es": {
        "course": "No te olvides de «{title}»: no lo tocas hace {age}.",
        "shopping": "Tenías una compra abierta en {domain} hace {age}. ¿La terminas o la descartas?",
        "application": "Dejaste a medias «{title}» hace {age}.",
        "work": "«{title}» sigue pendiente ({age}).",
        "reading": "Pendiente de leer: «{title}» ({age}).",
        "video": "Pendiente de ver: «{title}» ({age}).",
        "research": "El hilo de investigación «{title}» sigue guardado ({age}).",
        "other": "«{title}» sigue guardado ({age}).",
        "searched": " Llegaste buscando \"{term}\".",
        "downloaded": " Desde ahí bajaste {file}.",
        "tab_title": "{emoji} Pendiente",
        "reminder_title": "⏰ Recordatorio",
        "digest_title": "📌 {n} pendientes",
        "digest": "{summary}. Abre la lista para decidir qué hacer con ellos.",
        "threads_summary": "{n} pendientes, pero el grafo los une en {t} hilos + {s} sueltos",
        "resume_item": "«{topic}»: trabajaste en ello {days}, la última vez hace {idle}. Te quedaste en «{where}».",
        "resume_ask_one": "¿Quieres retomar «{a}»?",
        "resume_ask_two": "¿Quieres retomar «{a}» o «{b}»?",
        "resume_ask_many": "¿Quieres retomar «{a}», «{b}» o «{c}»?",
        "resume_none": "Nada que retomar: ningún tema en el que trabajaras y lo dejaras un día o más.",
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
