"""Spoken driver prompts. Non-blocking and rate-limited so the loop never waits on speech.

Uses pyttsx3 (Windows SAPI5) if installed, otherwise prints. The driver should only ever
need to listen, never look at or touch the laptop.
"""
from __future__ import annotations

import queue
import threading
import time
from typing import Callable

# Default minimum seconds between repeats of the same message key.
DEFAULT_GAPS: dict[str, float] = {"hold": 4.0, "cell done": 2.0, "frozen": 10.0, "paused": 0.0, "resumed": 0.0}


class Voice:
    def __init__(self, enabled: bool = True, use_tts: bool = True, gaps: dict[str, float] | None = None,
                 clock: Callable[[], float] = time.monotonic, printer: Callable[[str], None] = print) -> None:
        self.enabled = enabled
        self.gaps = {**DEFAULT_GAPS, **(gaps or {})}
        self.clock = clock
        self.printer = printer
        self._last: dict[str, float] = {}
        self._q: queue.Queue[str | None] = queue.Queue(maxsize=8)
        self._tts_available = False
        if use_tts and enabled:
            try:
                import pyttsx3  # type: ignore[import-not-found]  # noqa: F401
                self._tts_available = True
            except ImportError:
                printer("[voice] pyttsx3 not installed; prompts will be printed only")
        self._thread = threading.Thread(target=self._worker, name="voice", daemon=True)
        self._thread.start()

    def say(self, key: str, text: str | None = None) -> bool:
        """Queue `text` (default: key). Returns False if suppressed by rate limit or a full queue."""
        if not self.enabled:
            return False
        now = self.clock()
        last = self._last.get(key)
        if last is not None and now - last < self.gaps.get(key, 3.0):
            return False
        try:
            self._q.put_nowait(text or key)
        except queue.Full:
            return False  # never block the tuning loop for speech
        self._last[key] = now
        return True

    def _worker(self) -> None:
        engine = None
        if self._tts_available:
            try:
                import pyttsx3  # type: ignore[import-not-found]
                engine = pyttsx3.init()  # must be created on the thread that uses it
            except Exception as e:  # driver/SAPI problems: fall back to printing
                self.printer(f"[voice] TTS init failed ({e}); printing instead")
        while True:
            msg = self._q.get()
            if msg is None:
                break
            self.printer(f"[voice] {msg}")
            if engine is not None:
                try:
                    engine.say(msg)
                    engine.runAndWait()
                except Exception as e:
                    self.printer(f"[voice] TTS error ({e}); printing only from now on")
                    engine = None

    def close(self, wait_s: float = 5.0) -> None:
        try:
            self._q.put(None, timeout=wait_s)
        except queue.Full:
            return
        self._thread.join(timeout=wait_s)
