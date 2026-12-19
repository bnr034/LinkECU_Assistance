"""PCLink 7.x table clipboard format ("Export to Clipboard" / "Import from Clipboard").

Verified on PCLink 7.8.2 with the Fury default map (19 Dec 2026):
- Clipboard format name "LinkFileStorageClipBoard", UTF-16LE, no BOM, trailing NUL.
- One <LinkTableImportExportInfoV2> element. CellValues are row-major, first row = lowest
  Y-axis value (top of the grid), columns = X axis ascending.
- XAxisValues / YAxisValues are padded past the real size (X repeats its last value, Y pads
  with 0), so the real size comes from ColumnCount and len(CellValues).
- XAxisFunction 1000 = engine speed, YAxisFunction 1091 = MGP (inferred from on-screen labels).

To write, we change only the CellValues attribute text and keep the rest byte-identical.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass

from .table import FuelTable

CLIPBOARD_FORMAT = "LinkFileStorageClipBoard"
ELEMENT = "LinkTableImportExportInfoV2"
_CELLS_RE = re.compile(r'(CellValues=")([^"]*)(")')


@dataclass
class PCLinkTable:
    xml: str                   # the exported document, kept verbatim
    x_function: str
    y_function: str
    table: FuelTable


def parse(xml: str) -> PCLinkTable:
    root = ET.fromstring(xml)
    el = root if root.tag == ELEMENT else root.find(ELEMENT)
    if el is None:
        raise ValueError(f"no <{ELEMENT}> element: not a PCLink table export")
    cols = int(el.attrib["ColumnCount"])
    cells = [float(v) for v in el.attrib["CellValues"].split(",")]
    if cols < 2 or len(cells) % cols:
        raise ValueError(f"{len(cells)} cell values do not fit ColumnCount={cols}")
    rows = len(cells) // cols
    x = [float(v) for v in el.attrib["XAxisValues"].split(",")][:cols]
    y = [float(v) for v in el.attrib["YAxisValues"].split(",")][:rows]
    if len(x) != cols or len(y) != rows:
        raise ValueError("axis lists shorter than table size")
    values = [cells[r * cols:(r + 1) * cols] for r in range(rows)]
    table = FuelTable(rpm_axis=x, load_axis=y, values=values)  # validates strictly increasing axes
    if _CELLS_RE.search(xml) is None:
        raise ValueError("CellValues attribute not found in raw text")
    return PCLinkTable(xml=xml, x_function=el.attrib.get("XAxisFunction", ""),
                       y_function=el.attrib.get("YAxisFunction", ""), table=table)


def fmt(v: float, decimals: int = 4) -> str:
    """PCLink style: '.' decimal point, no trailing zeros (63.3, 62)."""
    s = f"{v:.{decimals}f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def with_values(src: PCLinkTable, values: list[list[float]]) -> str:
    """Return src.xml with CellValues replaced; axes and everything else untouched."""
    rows, cols = src.table.shape
    if len(values) != rows or any(len(r) != cols for r in values):
        raise ValueError("values shape differs from the exported table")
    text = ",".join(fmt(v) for row in values for v in row)
    out, n = _CELLS_RE.subn(lambda m: m.group(1) + text + m.group(3), src.xml, count=1)
    if n != 1:
        raise ValueError("CellValues attribute not found")
    return out


def encode_clipboard(xml: str) -> bytes:
    return xml.encode("utf-16-le") + b"\x00\x00"


def decode_clipboard(data: bytes) -> str:
    text = data.decode("utf-16-le")
    return text.split("\x00", 1)[0]
