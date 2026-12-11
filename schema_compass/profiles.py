"""Column profiles: a few statistics per column that help a reviewer confirm a mapping at a glance.

A profile file has one row per column: the table and column, plus any of row count, null share,
distinct count, minimum, maximum and a few example values. Schema Compass never connects to the
data. Owners run a query (``profile_sql`` writes one per table), review the result, and upload it.
Example values are optional; leave them out for sensitive columns.
"""
from __future__ import annotations

import re

from .catalog import Catalog, Table
from .value_maps import quote_text

ALIASES = {
    "table": ("table_name", "table_physical_name", "table", "table_fqn", "fully_qualified_table_name"),
    "column": ("column_name", "column_physical_name", "column", "field_name", "field"),
    "row_count": ("row_count", "rows", "total_rows", "record_count", "count"),
    "null_pct": ("null_pct", "null_percent", "null_percentage", "pct_null", "percent_null", "nulls_pct"),
    "null_fraction": ("null_rate", "null_fraction", "null_ratio"),
    "null_count": ("null_count", "nulls", "num_nulls"),
    "distinct_count": ("distinct_count", "distinct", "distinct_values", "ndv", "approx_distinct", "cardinality",
                       "unique_count"),
    "min_value": ("min_value", "min", "minimum"),
    "max_value": ("max_value", "max", "maximum"),
    "samples": ("sample_values", "samples", "examples", "example_values", "top_values"),
}
QUALIFIERS = (("table_catalog", "catalog", "database", "database_name", "catalog_name"),
              ("table_schema", "schema", "schema_name"))
MAX_SAMPLES = 5
MAX_TEXT = 60
TEMPLATE = "table_name,column_name,row_count,null_pct,distinct_count,min_value,max_value,sample_values\n"


def _key(header) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(header or "").strip().lower()).strip("_")


def _number(value) -> float | None:
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value).replace(",", "").replace("%", "").strip())
    except ValueError:
        return None


def _text(value) -> str:
    text = " ".join(str(value).split()) if value not in (None, "") else ""
    return text if len(text) <= MAX_TEXT else text[:MAX_TEXT - 1] + "…"


def _samples(value) -> list[str]:
    if value in (None, ""):
        return []
    text = str(value)
    sep = "|" if "|" in text else ";" if ";" in text else ","
    return [_text(v) for v in text.split(sep) if v.strip()][:MAX_SAMPLES]


def profile_key(table: Table, column: str) -> str:
    return f"{table.id}|{column}"


def normalize_profiles(rows: list[dict], catalog: Catalog) -> tuple[dict[str, dict], dict]:
    """Match profile rows to the catalog's columns. Returns profiles keyed by ``profile_key`` and a report."""
    if not rows:
        raise ValueError("The file has no rows.")
    headers = {_key(h): h for h in rows[0].keys() if h is not None}
    found = {field: next((headers[a] for a in aliases if a in headers), None) for field, aliases in ALIASES.items()}
    if not found["table"] or not found["column"]:
        raise ValueError("A profile file needs table_name and column_name columns. "
                         f"Headers found: {', '.join(list(headers.values())[:15])}")
    if not any(found[f] for f in ALIASES if f not in ("table", "column")):
        raise ValueError("No statistics found. Add at least one of row_count, null_pct, distinct_count, "
                         "min_value, max_value or sample_values.")
    qualifiers = [next((headers[a] for a in group if a in headers), None) for group in QUALIFIERS]
    profiles, unmatched = {}, []
    for row in rows:
        get = lambda field: row.get(found[field]) if found[field] else None
        table_name, column_name = _text(get("table")), str(get("column") or "").strip()
        if not table_name or not column_name:
            continue
        prefix = [str(row.get(q)).strip() for q in qualifiers if q and row.get(q) not in (None, "")]
        if prefix and "." not in table_name:
            table_name = ".".join(prefix + [table_name])
        try:
            table = catalog.find_table(table_name)
        except ValueError:
            table = None
        column = table.column(column_name) if table else None
        if column is None:
            unmatched.append(f"{table_name}.{column_name}")
            continue
        rows_n, nulls = _number(get("row_count")), _number(get("null_count"))
        null_pct = _number(get("null_pct"))
        if null_pct is None and _number(get("null_fraction")) is not None:
            fraction = _number(get("null_fraction"))
            null_pct = fraction * 100 if fraction <= 1 else fraction
        if null_pct is None and nulls is not None and rows_n:
            null_pct = 100 * nulls / rows_n
        distinct = _number(get("distinct_count"))
        profile = dict(row_count=int(rows_n) if rows_n is not None else None,
                       null_pct=round(min(max(null_pct, 0), 100), 2) if null_pct is not None else None,
                       distinct_count=int(distinct) if distinct is not None else None,
                       min_value=_text(get("min_value")), max_value=_text(get("max_value")),
                       samples=_samples(get("samples")))
        profiles[profile_key(table, column.name)] = profile
    if not profiles:
        raise ValueError("No row matched a table and column in the metadata. Check that table_name and "
                         f"column_name use the same names as the metadata (first unmatched: {', '.join(unmatched[:3])}).")
    report = dict(columns=len(profiles), unmatched=len(unmatched), unmatched_examples=unmatched[:5],
                  with_samples=sum(bool(p["samples"]) for p in profiles.values()))
    return profiles, report


def profile_sql(table: Table) -> str:
    """A query that profiles every column of a table, in the table's platform's SQL. No example values:
    owners add those deliberately, if at all."""
    if table.platform == "DATABRICKS":
        quote = lambda name: "`" + name.replace("`", "``") + "`"
    else:
        quote = lambda name: '"' + name.replace('"', '""') + '"'
    literal = lambda text: quote_text(text, table.platform)
    parts = []
    for column in table.columns:
        c = quote(column.name)
        parts.append(f"SELECT {literal(table.name)} AS table_name, {literal(column.name)} AS column_name, "
                     f"COUNT(*) AS row_count, ROUND(100 * (COUNT(*) - COUNT({c})) / NULLIF(COUNT(*), 0), 2) AS null_pct, "
                     f"COUNT(DISTINCT {c}) AS distinct_count, CAST(MIN({c}) AS STRING) AS min_value, "
                     f"CAST(MAX({c}) AS STRING) AS max_value FROM {table.name}")
    header = (f"-- Column profile for {table.name} ({table.platform.title()}). Run it, check the result, and save it as CSV.\n"
              "-- Then upload it under Project setup > Column profiles. Remove min/max for sensitive columns,\n"
              "-- and lines for types MIN/MAX can't compare (such as VARIANT, ARRAY or MAP).\n"
              "-- Optional: add a sample_values column with a few examples joined by |.\n")
    return header + "\nUNION ALL\n".join(parts) + ";\n"
