"""Value mappings: how a field's source codes become target values (A to ACTIVE, Y to true).

A value mapping belongs to one target field. It lists source values with the target value each one
becomes, and says what happens to any other value: leave it empty (NULL), keep it as it is, or use a
fixed value. Draft SQL turns it into a CASE expression and a check for source values it doesn't cover.
"""
from __future__ import annotations

import re

from .text import type_family

DEFAULTS = ("null", "keep", "value")
MAX_ENTRIES = 1000
MAX_VALUE = 200
SOURCE_HEADERS = ("source_value", "source", "source_code", "from", "from_value", "code", "old_value", "legacy_value")
TARGET_HEADERS = ("target_value", "target", "target_code", "to", "to_value", "value", "new_value", "maps_to")
NUMBER = re.compile(r"-?\d+(\.\d+)?")


def _clean(value) -> str:
    text = "" if value is None else str(value).strip()
    if len(text) > MAX_VALUE:
        raise ValueError(f"Values are limited to {MAX_VALUE} characters: {text[:40]}…")
    return text


def normalize(entries: list[dict], default_kind: str = "null", default_value: str = "") -> dict:
    """Check a value mapping. Raises ValueError naming the problem. An empty list clears the mapping."""
    clean, seen = [], {}
    for number, entry in enumerate(entries or [], 1):
        source, target = _clean(entry.get("source")), _clean(entry.get("target"))
        if not source and not target:
            continue  # a blank row from the form
        if not source:
            raise ValueError(f"Row {number}: enter the source value that becomes {target}.")
        if not target:
            raise ValueError(f"Row {number}: enter what {source} becomes.")
        if source in seen:
            raise ValueError(f"{source} is listed twice (rows {seen[source]} and {number}).")
        seen[source] = number
        clean.append(dict(source=source, target=target))
    if len(clean) > MAX_ENTRIES:
        raise ValueError(f"At most {MAX_ENTRIES} values per field.")
    kind = (default_kind or "null").strip().lower()
    if kind not in DEFAULTS:
        raise ValueError("For other values, choose empty (null), keep the source value, or a fixed value.")
    value = _clean(default_value) if kind == "value" else ""
    if kind == "value" and not value:
        raise ValueError("Enter the value that every other source value becomes.")
    return dict(entries=clean, default_kind=kind, default_value=value)


def parse_rows(rows: list[dict]) -> list[dict]:
    """Source and target values from an uploaded sheet with headers such as source_value and target_value."""
    if not rows:
        raise ValueError("The file has no rows.")
    keys = {re.sub(r"[^a-z0-9]+", "_", str(h or "").strip().lower()).strip("_"): h for h in rows[0] if h is not None}
    source = next((keys[h] for h in SOURCE_HEADERS if h in keys), None)
    target = next((keys[h] for h in TARGET_HEADERS if h in keys), None)
    if not source or not target:
        raise ValueError("A value mapping file needs source_value and target_value columns. "
                         f"Headers found: {', '.join(str(h) for h in list(keys.values())[:10])}")
    return [dict(source=row.get(source), target=row.get(target)) for row in rows]


def summary(value_map: dict | None) -> str:
    """A short description for sheets and comparisons: "3 values, others empty"."""
    if not value_map or not value_map.get("entries"):
        return ""
    n = len(value_map["entries"])
    other = dict(null="others empty", keep="others kept",
                 value=f"others become {value_map.get('default_value', '')}")[value_map.get("default_kind", "null")]
    return f"{n} value{'s' if n != 1 else ''}, {other}"


def quote_text(text: str, platform: str = "SNOWFLAKE") -> str:
    """A SQL string literal. Snowflake doubles a quote ('O''K'). Databricks reads '' as two adjacent literals
    joined together ('O''K' is OK), so there a quote is \\' and a backslash is \\\\."""
    if platform == "DATABRICKS":
        return "'" + text.replace("\\", "\\\\").replace("'", "\\'") + "'"
    return "'" + text.replace("'", "''") + "'"


def literal(value: str, data_type: str | None, platform: str = "SNOWFLAKE") -> str:
    """A SQL literal for a value of a column's type: numbers and booleans bare when they read as such."""
    family = type_family(data_type)
    if family in ("INTEGER", "DECIMAL") and NUMBER.fullmatch(value):
        return value
    if family == "BOOLEAN" and value.lower() in ("true", "false"):
        return value.upper()
    return quote_text(value, platform)


def case_expression(ref: str, value_map: dict, source_type: str | None, target_type: str | None,
                    platform: str = "SNOWFLAKE") -> str:
    """CASE ref WHEN 'A' THEN 'ACTIVE' ... ELSE <default> END, cast to the target type when its values
    had to be written as text."""
    whens = [f"WHEN {literal(e['source'], source_type, platform)} THEN {literal(e['target'], target_type, platform)}"
             for e in value_map["entries"]]
    kind = value_map.get("default_kind", "null")
    other = ref if kind == "keep" else \
        literal(value_map["default_value"], target_type, platform) if kind == "value" else "NULL"
    lines = "".join(f"\n        {w}" for w in whens)
    expr = f"CASE {ref}{lines}\n        ELSE {other}\n    END"
    quoted = any(literal(e["target"], target_type).startswith("'") for e in value_map["entries"])
    family = type_family(target_type)
    if target_type and family and family != "TEXT" and (quoted or kind == "keep"):
        expr = f"CAST({expr} AS {target_type})"
    return expr


def source_list(value_map: dict, source_type: str | None, platform: str = "SNOWFLAKE") -> str:
    return ", ".join(literal(e["source"], source_type, platform) for e in value_map["entries"])
