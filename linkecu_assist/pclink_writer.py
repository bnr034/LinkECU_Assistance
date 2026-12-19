"""Writes the fuel table through PCLink's own Import/Export-to-Clipboard (whole table at once).

Every write is: export -> check the table is exactly what we last saw -> change one cell ->
import -> export again -> check that only that cell changed, to the requested value.
Any mismatch raises, which makes the app freeze all further writes.

This sends NO keystrokes to PCLink (so no F2/F3/F4/Ctrl+S can ever be sent) and never presses Alt.
The menu is driven by mouse clicks at positions relative to PCLink's window, from a calibration
file, because PCLink draws its own UI and exposes no accessibility tree (probe, 19 Dec 2026).

Unverified: that "Import from Clipboard" while ONLINE writes to ECU RAM the same way a typed
edit does. Check that offline->online on the bench, with the engine off, before road use.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Protocol

from . import pclink_xml
from .pclink_xml import PCLinkTable


class Clipboard(Protocol):
    def get(self) -> bytes | None: ...
    def put(self, data: bytes) -> None: ...
    def clear(self) -> None: ...


class Menu(Protocol):
    def export_table(self) -> None: ...
    def import_table(self) -> None: ...


@dataclass
class Calibration:
    """Click positions in pixels from the top-left of the PCLink main window (Tuning layout).

    Defaults are from the 2714x1560 window on the user's PC. Recalibrate if the layout,
    window size or display scaling changes; the window size is checked before every write.
    """

    window_size: tuple[int, int] = (2714, 1560)
    table_cell: tuple[int, int] = (499, 239)        # any cell of Fuel Table 1
    import_export: tuple[int, int] = (610, 372)     # context menu: "Import/Export"
    submenu_path: tuple[int, int] = (900, 372)      # move right along the row to keep submenu open
    export_clip: tuple[int, int] = (1055, 372)      # "Export to Clipboard"
    import_clip: tuple[int, int] = (1070, 438)      # "Import from Clipboard"
    submenu_wait_s: float = 1.0
    settle_s: float = 0.5
    title_must_contain: str = "PCLink"
    expected_y_function: str = "1091"               # MGP
    expected_x_function: str = "1000"               # engine speed

    @classmethod
    def load(cls, path: str | Path) -> "Calibration":
        raw = json.loads(Path(path).read_text())
        for k in ("window_size", "table_cell", "import_export", "submenu_path", "export_clip", "import_clip"):
            if k in raw:
                raw[k] = tuple(raw[k])
        return cls(**raw)


class PCLinkTableWriter:
    def __init__(self, clipboard: Clipboard, menu: Menu, cal: Calibration | None = None,
                 tol: float = 0.05, sleep: Callable[[float], None] = time.sleep) -> None:
        self.clip = clipboard
        self.menu = menu
        self.cal = cal or Calibration()
        self.tol = tol
        self.sleep = sleep
        self.current: PCLinkTable = self._export()
        self._check_axes(self.current)

    # ---- helpers -----------------------------------------------------------
    def _export(self) -> PCLinkTable:
        self.clip.clear()
        self.menu.export_table()
        self.sleep(self.cal.settle_s)
        data = self.clip.get()
        if not data:
            raise RuntimeError("PCLink export put nothing on the clipboard")
        return pclink_xml.parse(pclink_xml.decode_clipboard(data))

    def _check_axes(self, t: PCLinkTable) -> None:
        if t.x_function != self.cal.expected_x_function or t.y_function != self.cal.expected_y_function:
            raise RuntimeError(f"unexpected table axes (X={t.x_function}, Y={t.y_function}): wrong table selected?")

    def _same(self, a: list[list[float]], b: list[list[float]], skip: tuple[int, int] | None = None) -> bool:
        for r, (ra, rb) in enumerate(zip(a, b)):
            for c, (va, vb) in enumerate(zip(ra, rb)):
                if (r, c) != skip and abs(va - vb) > self.tol:
                    return False
        return True

    # ---- TableWriter -----------------------------------------------------------
    @property
    def table(self):
        return self.current.table

    def read_cell(self, row: int, col: int) -> float:
        return self.current.table.values[row][col]

    def write_cell(self, row: int, col: int, value: float) -> bool:
        before = self._export()
        self._check_axes(before)
        if before.table.rpm_axis != self.current.table.rpm_axis or before.table.load_axis != self.current.table.load_axis:
            raise RuntimeError("table axes changed in PCLink since start")
        if not self._same(before.table.values, self.current.table.values):
            raise RuntimeError("fuel table changed in PCLink outside the app; stopping")

        new_values = [list(r) for r in before.table.values]
        new_values[row][col] = round(value, 4)
        self.clip.put(pclink_xml.encode_clipboard(pclink_xml.with_values(before, new_values)))
        self.menu.import_table()
        self.sleep(self.cal.settle_s)

        after = self._export()
        self._check_axes(after)
        ok = (abs(after.table.values[row][col] - value) <= self.tol
              and self._same(after.table.values, before.table.values, skip=(row, col)))
        self.current = after
        return ok


# ---- Windows backends (lazy imports; only on the tuning PC) -------------------------
def make_dpi_aware() -> None:
    """Use real pixels for window rects and cursor positions.

    Without this, on a scaled display (the tuning PC runs 150%) Windows reports scaled sizes
    and SetCursorPos clicks at the wrong place. Must run before any window/cursor call.
    """
    import ctypes
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)      # per-monitor aware (Win 8.1+)
    except (AttributeError, OSError):
        ctypes.windll.user32.SetProcessDPIAware()
    # SetProcessDpiAwareness returns E_ACCESSDENIED if awareness was already set: that's fine.


class WinClipboard:
    def __init__(self) -> None:
        import win32clipboard  # pywin32
        self._w = win32clipboard
        self.fmt = win32clipboard.RegisterClipboardFormat(pclink_xml.CLIPBOARD_FORMAT)

    def _open(self) -> None:
        for _ in range(20):
            try:
                self._w.OpenClipboard()
                return
            except Exception:
                time.sleep(0.05)
        raise RuntimeError("could not open the clipboard")

    def get(self) -> bytes | None:
        self._open()
        try:
            if not self._w.IsClipboardFormatAvailable(self.fmt):
                return None
            return bytes(self._w.GetClipboardData(self.fmt))
        finally:
            self._w.CloseClipboard()

    def put(self, data: bytes) -> None:
        self._open()
        try:
            self._w.EmptyClipboard()
            self._w.SetClipboardData(self.fmt, data)
        finally:
            self._w.CloseClipboard()

    def clear(self) -> None:
        self._open()
        try:
            self._w.EmptyClipboard()
        finally:
            self._w.CloseClipboard()


@dataclass
class WinMenu:
    """Clicks PCLink's table context menu. Never sends keys, never presses Alt."""

    cal: Calibration = field(default_factory=Calibration)

    def __post_init__(self) -> None:
        import ctypes
        make_dpi_aware()
        import win32gui  # pywin32
        self._u = ctypes.windll.user32
        self._g = win32gui

    def _window(self) -> tuple[int, int]:
        hwnd = self._g.GetForegroundWindow()
        title = self._g.GetWindowText(hwnd)
        if self.cal.title_must_contain.lower() not in title.lower():
            raise RuntimeError(f"PCLink is not the foreground window (found {title!r})")
        l, t, r, b = self._g.GetWindowRect(hwnd)
        if (r - l, b - t) != tuple(self.cal.window_size):
            raise RuntimeError(f"PCLink window is {r - l}x{b - t}, calibration is for {self.cal.window_size}")
        return l, t

    def _click(self, origin, pos, right: bool = False) -> None:
        self._u.SetCursorPos(origin[0] + pos[0], origin[1] + pos[1])
        down, up = (0x0008, 0x0010) if right else (0x0002, 0x0004)
        self._u.mouse_event(down, 0, 0, 0, 0)
        self._u.mouse_event(up, 0, 0, 0, 0)

    def _move(self, origin, pos) -> None:
        self._u.SetCursorPos(origin[0] + pos[0], origin[1] + pos[1])

    def _open_submenu(self) -> tuple[int, int]:
        o = self._window()
        self._click(o, self.cal.table_cell)
        time.sleep(0.15)
        self._click(o, self.cal.table_cell, right=True)
        time.sleep(0.4)
        self._move(o, self.cal.import_export)
        time.sleep(self.cal.submenu_wait_s)
        self._move(o, self.cal.submenu_path)
        time.sleep(0.2)
        return o

    def export_table(self) -> None:
        o = self._open_submenu()
        self._click(o, self.cal.export_clip)

    def import_table(self) -> None:
        o = self._open_submenu()
        self._click(o, self.cal.import_clip)
