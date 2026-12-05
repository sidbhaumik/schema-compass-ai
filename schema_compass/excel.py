"""Excel versions of the mapping sheets: one sheet per table, coloured status, frozen headers,
filters, and dropdowns for the columns a reviewer fills in, so the file imports back cleanly."""
from __future__ import annotations

import io
import re

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from .feedback import MAPPING_TYPES

STATUS_CHOICES = ("Mapped", "No source", "Needs research", "Rejected", "To do")
TYPE_CHOICES = tuple(t for types in MAPPING_TYPES.values() for t in types)
STATUS_FILLS = {  # light fills that read in Excel's light and dark themes
    "mapped": "D9EFE5", "no source": "E6E9EA", "needs research": "FBE3D6", "to do": "FBF0D9", "rejected": "F6D5D5",
}
WRAP = {"why", "checks_before_use", "evidence", "recommendation", "transformation", "notes", "problems"}
MAX_WIDTH = 60
HEADER_FILL = PatternFill("solid", fgColor="0F6B55")


def sheet_title(name: str, used: set[str]) -> str:
    """Excel sheet names: at most 31 characters, none of []:*?/\\, unique in the workbook."""
    base = re.sub(r"[\[\]:*?/\\]", "_", name.split(".")[-1] or "Sheet")[:31] or "Sheet"
    title, n = base, 2
    while title.casefold() in used:
        suffix = f" ({n})"
        title, n = base[:31 - len(suffix)] + suffix, n + 1
    used.add(title.casefold())
    return title


def _write(ws, columns: list[str], rows: list[dict], editable: bool):
    ws.append(columns)
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(vertical="top")
    for row in rows:
        ws.append([row.get(c, "") for c in columns])
    widths = {c: len(c) for c in columns}
    status_at = columns.index("reviewer_status") + 1 if "reviewer_status" in columns else \
        columns.index("status") + 1 if "status" in columns else None
    for r, values in enumerate(ws.iter_rows(min_row=2), start=2):
        for cell, column in zip(values, columns):
            if isinstance(cell.value, str):
                cell.data_type = "s"  # never a formula, whatever the text starts with
                widths[column] = max(widths[column], min(len(cell.value), MAX_WIDTH))
            elif cell.value is not None:
                widths[column] = max(widths[column], len(str(cell.value)))
            cell.alignment = Alignment(vertical="top", wrap_text=column in WRAP)
        if status_at:
            fill = STATUS_FILLS.get(str(ws.cell(r, status_at).value or "").replace("_", " ").casefold())
            if fill:
                ws.cell(r, status_at).fill = PatternFill("solid", fgColor=fill)
    for i, column in enumerate(columns, 1):
        ws.column_dimensions[get_column_letter(i)].width = min(MAX_WIDTH, widths[column] + 2)
    ws.freeze_panes = "C2" if columns[:2] == ["target_table", "target_column"] else "A2"
    if rows:
        ws.auto_filter.ref = f"A1:{get_column_letter(len(columns))}{len(rows) + 1}"
    if editable and rows:
        last = len(rows) + 1
        for name, choices in (("reviewer_status", STATUS_CHOICES), ("mapping_type", TYPE_CHOICES)):
            if name in columns:
                letter = get_column_letter(columns.index(name) + 1)
                rule = DataValidation(type="list", formula1='"' + ",".join(choices) + '"', allow_blank=True,
                                      showErrorMessage=True, errorTitle="Pick from the list",
                                      error=f"{name} must be one of: {', '.join(choices)}")
                rule.add(f"{letter}2:{letter}{last}")
                ws.add_data_validation(rule)


def workbook(sheets: list[tuple[str, list[str], list[dict]]], editable: bool = False) -> bytes:
    """sheets: (name, columns, rows). Returns the .xlsx bytes."""
    wb = Workbook()
    wb.remove(wb.active)
    used: set[str] = set()
    for name, columns, rows in sheets:
        _write(wb.create_sheet(sheet_title(name, used)), columns, rows, editable)
    if not wb.sheetnames:
        wb.create_sheet("Empty")
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()
