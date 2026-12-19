"""Pause switch: a hotkey (any USB button that sends a keystroke works) plus a programmatic toggle.

Uses the optional `keyboard` package (Windows; on Linux it needs root). Without it there is
no hotkey; a warning is printed and only programmatic toggling works.
"""
from __future__ import annotations

import threading
from typing import Callable


class PauseSwitch:
    def __init__(self, hotkey: str | None = "pause", printer: Callable[[str], None] = print) -> None:
        self._lock = threading.Lock()
        self._paused = False
        self.hotkey: str | None = None
        self._kb = None
        if hotkey:
            try:
                import keyboard  # type: ignore[import-not-found]
                keyboard.add_hotkey(hotkey, self.toggle)
                self._kb = keyboard
                self.hotkey = hotkey
            except ImportError:
                printer("[pause] WARNING: `keyboard` package not installed; no pause hotkey available")
            except Exception as e:  # e.g. not root on Linux, unknown key name
                printer(f"[pause] WARNING: could not register hotkey {hotkey!r} ({e}); no pause hotkey available")

    @property
    def paused(self) -> bool:
        with self._lock:
            return self._paused

    def toggle(self) -> None:
        with self._lock:
            self._paused = not self._paused

    def set(self, paused: bool) -> None:
        with self._lock:
            self._paused = paused

    def close(self) -> None:
        if self._kb is not None and self.hotkey:
            try:
                self._kb.remove_hotkey(self.hotkey)
            except Exception:
                pass
