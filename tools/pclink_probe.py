"""Read-only probe of the PCLink window's accessibility tree (Windows only).

Purpose: decide how PCLinkUIWriter can find, set and read back a fuel table cell.
It sends NO keystrokes or clicks; it only inspects. Open PCLink, open a map file
(offline is fine), open Fuel Table 1, then run:

    pip install pywinauto
    python tools/pclink_probe.py --out probe_report.txt

The report lists every control under the PCLink window for both the "uia" and
"win32" backends, and flags controls that expose Grid/Table/Value patterns
(which would let us read and set cells without OCR).
"""
from __future__ import annotations

import argparse
import platform
import sys
from pathlib import Path


def dump(backend: str, title_re: str, max_depth: int, lines: list[str]) -> None:
    from pywinauto import Desktop

    lines.append(f"\n===== backend={backend} =====")
    wins = [w for w in Desktop(backend=backend).windows() if _match(w, title_re)]
    if not wins:
        lines.append("No window matched. Open titles:")
        for w in Desktop(backend=backend).windows():
            lines.append(f"  - {w.window_text()!r} class={w.class_name()!r}")
        return
    flagged: list[str] = []
    for w in wins:
        lines.append(f"WINDOW {w.window_text()!r} class={w.class_name()!r}")
        _walk(w, 0, max_depth, lines, flagged, backend)
    lines.append(f"\n-- {backend}: controls exposing grid/table/value patterns: {len(flagged)}")
    lines.extend("  " + f for f in flagged)


def _match(w, title_re: str) -> bool:
    import re
    try:
        return re.search(title_re, w.window_text() or "", re.I) is not None
    except Exception:
        return False


def _walk(ctrl, depth: int, max_depth: int, lines: list[str], flagged: list[str], backend: str) -> None:
    try:
        info = ctrl.element_info
        name = (info.name or "")[:60]
        ctype = getattr(info, "control_type", None) or info.class_name
        rect = info.rectangle
        desc = f"{'  ' * depth}{ctype} name={name!r} class={info.class_name!r} auto_id={getattr(info, 'automation_id', '')!r} rect={rect}"
        lines.append(desc)
        if backend == "uia":
            pats = _patterns(ctrl)
            if pats:
                lines.append(f"{'  ' * depth}  patterns={pats}")
                if {"Grid", "Table", "Value"} & set(pats):
                    flagged.append(desc.strip() + f" patterns={pats}")
    except Exception as e:  # keep going; a broken node must not stop the probe
        lines.append(f"{'  ' * depth}<error reading control: {e}>")
        return
    if depth >= max_depth:
        return
    try:
        children = ctrl.children()
    except Exception:
        return
    for ch in children:
        _walk(ch, depth + 1, max_depth, lines, flagged, backend)


def _patterns(ctrl) -> list[str]:
    out = []
    el = ctrl.element_info.element
    from pywinauto.uia_defines import IUIA
    ids = {
        "Grid": IUIA().UIA_dll.UIA_GridPatternId,
        "Table": IUIA().UIA_dll.UIA_TablePatternId,
        "Value": IUIA().UIA_dll.UIA_ValuePatternId,
        "GridItem": IUIA().UIA_dll.UIA_GridItemPatternId,
        "Invoke": IUIA().UIA_dll.UIA_InvokePatternId,
        "LegacyIAccessible": IUIA().UIA_dll.UIA_LegacyIAccessiblePatternId,
    }
    for name, pid in ids.items():
        try:
            if el.GetCurrentPattern(pid):
                out.append(name)
        except Exception:
            pass
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--title", default=r"PC ?Link", help="regex for the PCLink window title")
    ap.add_argument("--depth", type=int, default=12)
    ap.add_argument("--out", default="probe_report.txt")
    a = ap.parse_args()
    if platform.system() != "Windows":
        print("This probe must run on the Windows PC where PCLink is installed.", file=sys.stderr)
        return 2
    try:
        import pywinauto  # noqa: F401
    except ImportError:
        print("Install pywinauto first: pip install pywinauto", file=sys.stderr)
        return 2
    lines: list[str] = [f"python {sys.version}", f"windows {platform.version()}"]
    for backend in ("uia", "win32"):
        try:
            dump(backend, a.title, a.depth, lines)
        except Exception as e:
            lines.append(f"backend {backend} failed: {e}")
    Path(a.out).write_text("\n".join(lines), encoding="utf-8")
    print(f"Wrote {a.out} ({len(lines)} lines)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
