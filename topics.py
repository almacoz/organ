"""
topics.py - make keyword lookups survive the Spanish / English gap.

Browser history is written in whatever language each site uses, while the user asks in their own:
"certificaciones" never matches "MongoDB Certified Developer". When a literal lookup finds nothing,
`variants()` yields progressively looser alternatives: accent-free, a short root ("certif"), and
a small bilingual synonym set for the intents people actually ask about. No dependencies, no model.
"""
from __future__ import annotations

import re
import unicodedata

#: root -> words that mean the same thing in titles / URLs (both languages). Roots are matched as prefixes.
_SYNONYMS: dict[str, tuple[str, ...]] = {
    "certif": ("certif", "course", "academy", "university", "badge"),
    "curso": ("course", "curso", "learn", "academy", "lesson"),
    "course": ("course", "curso", "learn", "academy", "lesson"),
    "examen": ("examen", "exam ", "certif", "quiz"),
    "exam": ("exam", "examen", "certif", "quiz"),
    "factura": ("invoice", "factura", "receipt", "recibo"),
    "invoice": ("invoice", "factura", "receipt"),
    "compra": ("cart", "carrito", "checkout", "order", "pedido"),
    "carrito": ("cart", "carrito", "checkout"),
    "trabajo": ("job", "empleo", "career", "vacante", "apply"),
    "empleo": ("job", "empleo", "career", "vacante", "apply"),
    "postula": ("apply", "application", "postula", "registro", "register"),
    "arriendo": ("arriendo", "rent", "apartamento", "apartment", "inmueble"),
    "apartamento": ("apartamento", "apartment", "arriendo", "rent"),
    "video": ("video", "youtube", "watch"),
    "articulo": ("article", "blog", "post", "paper"),
    "documento": ("doc", "document", "documento", "pdf"),
}

_STOP = {"de", "la", "el", "los", "las", "mis", "mi", "my", "the", "of", "y", "and", "que", "en", "a", "para",
         "sobre", "about", "con", "with", "un", "una"}


def fold(text: str) -> str:
    """Lowercase and strip accents: 'Certificación' -> 'certificacion'."""
    text = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in text if not unicodedata.combining(c))


def root(word: str) -> str:
    """A crude bilingual stem, long enough to stay specific: certificaciones -> certif, cursos -> curso."""
    w = fold(word)
    for suffix in ("aciones", "acion", "ations", "ation", "iones", "ion", "es", "s"):
        if w.endswith(suffix) and len(w) - len(suffix) >= 4:
            w = w[: -len(suffix)]
            break
    return w[:6] if len(w) > 6 else w


def variants(keyword: str, max_variants: int = 8) -> list[list[str]]:
    """
    Alternative word lists to try, in order, after the literal one failed. Each list is ANDed by the
    caller; the first ones stay close to the user's words, the last ones are single synonyms.
    """
    words = [w for w in keyword.lower().split() if w and fold(w) not in _STOP]
    if not words:
        return []
    out: list[list[str]] = []

    def add(v: list[str]) -> None:
        v = [x for x in v if x]
        if v and v not in out and v != [w.lower() for w in keyword.split()]:
            out.append(v)

    add([fold(w) for w in words])
    if 1 < len(words) <= 3:              # "mongo db" -> "mongodb", "graph academy" -> "graphacademy"
        add(["".join(fold(w) for w in words)])
    add([root(w) for w in words])
    syns: list[str] = []
    for w in words:
        r = root(w)
        for key, alts in _SYNONYMS.items():
            if r.startswith(key) or key.startswith(r) and len(r) >= 4:
                syns.extend(a for a in alts if a not in syns)
    rest = [root(w) for w in words if not any(root(w).startswith(k) or k.startswith(root(w)) for k in _SYNONYMS)]
    for s in syns:
        add([*rest, s] if rest else [s])
    if rest and len(words) > 1:          # finally, the topic words alone, without the intent word
        add(rest)
    return out[:max_variants]


def guess_lang(text: str) -> str:
    """'es' if the text looks Spanish, else 'en'. Good enough to pick the language of a canned question."""
    t = f" {fold(text)} "
    if any(c in text for c in "¿¡ñáéíóú"):
        return "es"
    hits = sum(w in t for w in (" que ", " qué ", " de ", " hice ", " tengo ", " mis ", " hoy ", " ayer ", " cosas ",
                                " para ", " pendiente", " donde ", " cual ", " revisar ", " como "))
    if re.search(r"\w(ciones|cion|dades|mente|itos?|itas?)\b|\b(cursos?|compras?|pendientes?|tareas?|ayer|hoy|"
                 r"cuales?|cuando|donde|tengo|quiero|necesito|mis|esta|estoy)\b", t):
        hits += 1
    return "es" if hits >= 1 else "en"
