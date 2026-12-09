"""
kawaii_loader.py - reactive multi-stage terminal animation for Organ's local agent.

Stages while waiting for the LLM / tools:
  * 0 - 4 s  : calm thinking ("pensando...", "pensando... ando")
  * 4 - 9 s  : patient + light patience jokes ("paciencia, en serio paciencia...", ".... ...")
  * > 9 s    : mildly worried / sweating with humor ("(⊙_⊙;) uy, esto está denso...")

Only when the answer is actually ready:
  * bingo    : jumps immediately to `(^ヮ^) 💡 ¡Bingo!`
  * dancing  : short victory dance before clearing the line and printing the answer.

Uses a daemon thread so it works cleanly with synchronous code and stays silent when
stderr is not a TTY (pipes / CI / pytest).
"""
from __future__ import annotations

import re
import sys
import threading
import time
from typing import TextIO

FRAMES: dict[str, dict[str, object]] = {
    "es": {
        "thinking": [
            "(・_・?) pensando.",
            "(・_・?) pensando..",
            "(・_・?) pensando...",
            "(・_・?) pensando... ando",
        ],
        "patient": [
            "(・_・;) paciencia, en serio paciencia...",
            "(・_・;) .... ...",
            "(・_・;) la paciencia es la madre de la ciencia...",
            "(・_・;) buscando entre tus grafos...",
        ],
        "worried": [
            "(⊙_⊙;) uy, esto está denso...",
            "(°△°;) .... ... ya casito, pere...",
            "(⊙_⊙;) paciencia nivel monje tibetano...",
            "(°△°;) el grafo es grande pero yo puedo...",
        ],
        "bingo": "(^ヮ^) 💡 ¡Bingo!",
        "dancing": [
            "\\(^ヮ^)/ ♪ ¡Yeap!",
            "-(^ヮ^)- ¡Urrraa!",
            "/(^ヮ^)\\ ♫",
            "-(^ヮ^)- ¡Listo!",
        ],
    },
    "en": {
        "thinking": [
            "(・_・?) thinking.",
            "(・_・?) thinking..",
            "(・_・?) thinking...",
            "(・_・?) still thinking...",
        ],
        "patient": [
            "(・_・;) patience, seriously patience...",
            "(・_・;) .... ...",
            "(・_・;) patience is a virtue...",
            "(・_・;) digging through your graph...",
        ],
        "worried": [
            "(⊙_⊙;) whoa, this one is deep...",
            "(°△°;) .... ... almost there, I swear",
            "(⊙_⊙;) zen-level patience activated...",
            "(°△°;) big graph, tiny brain, hang on...",
        ],
        "bingo": "(^ヮ^) 💡 Bingo!",
        "dancing": [
            "\\(^ヮ^)/ ♪ Yeap!",
            "-(^ヮ^)- Hooray!",
            "/(^ヮ^)\\ ♫",
            "-(^ヮ^)- Done!",
        ],
    },
}

_ES_HINT = re.compile(
    r"[¿¡áéíóúñ]|(\b(qué|que|cómo|como|dónde|donde|cuál|cual|ayer|hoy|hola|pasas|dime|muestra|"
    r"busca|buscar|páginas|paginas|archivo|pestañas|pendiente|recordar|certificaciones|gracias)\b)",
    re.IGNORECASE,
)


def detect_lang(text: str) -> str:
    """Return 'es' when `text` looks Spanish, otherwise 'en'."""
    return "es" if _ES_HINT.search(text or "") else "en"


class KawaiiCLILoader:
    """Single-line reactive CLI spinner: thinking -> patient -> worried -> bingo -> dancing."""

    def __init__(
        self,
        lang: str = "es",
        *,
        stream: TextIO | None = None,
        enabled: bool | None = None,
        base_speed: float = 0.45,
    ) -> None:
        self.lang = "es" if lang == "es" else "en"
        self.stream = stream if stream is not None else sys.stderr
        self.enabled = bool(getattr(self.stream, "isatty", lambda: False)()) if enabled is None else enabled
        self.base_speed = base_speed
        self._phase = "idle"
        self._stop_evt = threading.Event()
        self._wake_evt = threading.Event()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._start_time = 0.0
        self._last_len = 0

    def _clear_line_unlocked(self) -> None:
        if not self.enabled or not self._last_len:
            return
        self.stream.write("\r" + (" " * (self._last_len + 6)) + "\r")
        self.stream.flush()
        self._last_len = 0

    def _draw_unlocked(self, text: str) -> None:
        if not self.enabled:
            return
        pad = max(0, self._last_len - len(text))
        self.stream.write(f"\r{text}{' ' * pad}")
        self.stream.flush()
        self._last_len = max(self._last_len, len(text))

    def _loop(self) -> None:
        step = 0
        f = FRAMES[self.lang]
        thinking: list[str] = f["thinking"]  # type: ignore[assignment]
        patient: list[str] = f["patient"]    # type: ignore[assignment]
        worried: list[str] = f["worried"]    # type: ignore[assignment]
        bingo: str = f["bingo"]              # type: ignore[assignment]
        dancing: list[str] = f["dancing"]    # type: ignore[assignment]

        while not self._stop_evt.is_set():
            self._wake_evt.clear()
            with self._lock:
                phase = self._phase
                if phase == "thinking":
                    elapsed = time.monotonic() - self._start_time
                    if elapsed < 4.0:
                        text = thinking[step % len(thinking)]
                        delay = self.base_speed
                    elif elapsed < 9.0:
                        text = patient[step % len(patient)]
                        delay = max(0.85, self.base_speed * 2.0)
                    else:
                        text = worried[step % len(worried)]
                        delay = max(0.95, self.base_speed * 2.2)
                elif phase == "bingo":
                    text = bingo
                    delay = 0.45
                    self._phase = "dancing"
                    step = -1
                elif phase == "dancing":
                    text = dancing[step % len(dancing)]
                    delay = 0.25
                else:
                    break
                self._draw_unlocked(text)
            step += 1
            self._wake_evt.wait(delay)

    def start(self) -> None:
        self.stop()
        self._phase = "thinking"
        self._start_time = time.monotonic()
        self._stop_evt.clear()
        self._wake_evt.clear()
        if not self.enabled:
            return
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def log_line(self, line: str) -> None:
        """Print a tool-call line cleanly above the spinner without corrupting the animation."""
        with self._lock:
            self._clear_line_unlocked()
            self.stream.write(line + "\n")
            self.stream.flush()

    def celebrate_and_stop(self, dance_seconds: float = 1.35) -> None:
        """Jump immediately to ¡Bingo!, dance briefly, then stop and clear the line."""
        if not self.enabled or not self._thread:
            self.stop()
            return
        with self._lock:
            self._phase = "bingo"
        self._wake_evt.set()
        time.sleep(dance_seconds)
        self.stop()

    def stop(self) -> None:
        self._stop_evt.set()
        self._wake_evt.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.0)
        self._thread = None
        with self._lock:
            self._phase = "done"
            self._clear_line_unlocked()
