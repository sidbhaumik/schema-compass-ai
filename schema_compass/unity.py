"""Import table and column metadata from Unity Catalog, with the warehouse and access that data checks use.

Everything is read from each catalog's information_schema, which lists only what the person running the query is
allowed to see. No table is ever read. The app writes every query; catalog and schema names are quoted into it.
"""
from __future__ import annotations

import re

from .catalog import Catalog
from .checks import CheckError
from .connectors import DATABRICKS_SQL
from .value_maps import quote_text

HIDDEN = {"system", "hive_metastore", "__databricks_internal"}  # no user tables, or no information_schema
MAX_CATALOGS = 20
MAX_SCHEMAS = 200
_NAME = re.compile(r"[^`\x00-\x1f]{1,255}")


def check_name(name: str) -> str:
    if not _NAME.fullmatch(name or "") or name != name.strip():
        raise ValueError(f"{name!r} isn't a catalog or schema name.")
    return name


def list_catalogs(runner, token: str | None) -> list[str]:
    rows = runner.query("SHOW CATALOGS", token, what="import")
    return sorted({str(next(iter(r.values()))) for r in rows if r} - HIDDEN, key=str.casefold)


def list_schemas(runner, token: str | None, catalog: str) -> list[dict]:
    """Schemas with tables the person can see, and how many."""
    rows = runner.query(
        f"SELECT table_schema AS name, COUNT(*) AS tables\nFROM `{check_name(catalog)}`.information_schema.tables\n"
        "WHERE table_schema <> 'information_schema'\nGROUP BY table_schema\nORDER BY table_schema", token, what="import")
    return [dict(name=r["name"], tables=int(r["tables"])) for r in rows]


def fetch(runner, token: str | None, selection: dict[str, list[str]], max_rows: int) -> tuple[list[dict], list[str]]:
    """Metadata rows for {catalog: [schemas]}, and the tables skipped because Databricks lists no columns for them
    (seen in shared and sample catalogs)."""
    out, skipped = [], []
    for catalog, schemas in selection.items():
        names = ", ".join(quote_text(check_name(s), "DATABRICKS") for s in schemas)
        sql = DATABRICKS_SQL.format(catalog=f"`{check_name(catalog)}`", schema_filter=f"AND c.table_schema IN ({names})")
        rows = runner.query(sql.strip(), token, max_rows=max_rows, what="import")
        listed = runner.query(
            f"SELECT concat_ws('.', table_catalog, table_schema, table_name) AS name\n"
            f"FROM `{catalog}`.information_schema.tables\nWHERE table_schema IN ({names})", token, max_rows=max_rows, what="import")
        if not listed:
            raise CheckError(f"No tables you can see in {catalog}: {', '.join(schemas)}. Nothing was changed.")
        found = {r["TABLE_PHYSICAL_NAME"] for r in rows}
        skipped += sorted(r["name"] for r in listed if r["name"] not in found)
        if not rows:
            raise CheckError(f"Databricks lists no columns for the {len(listed)} table{'s' if len(listed) != 1 else ''} in "
                             f"{catalog}: {', '.join(schemas)}, so there's nothing to match on. Nothing was changed. "
                             "Export the columns to a CSV and upload it instead.")
        out += rows
        if len(out) > max_rows:
            raise CheckError(f"That's more than {max_rows:,} columns. Choose fewer schemas.")
    return out, skipped


def _schema_of(table: str) -> tuple[str, str] | None:
    parts = table.split(".")
    return (parts[0].casefold(), parts[1].casefold()) if len(parts) == 3 else None


def merge(new: list[dict], current: list[dict], selection: dict[str, list[str]], keep_others: bool) -> list[dict]:
    """The new rows, plus what Unity Catalog can't supply: business names (it has none) and descriptions it leaves
    empty come from the current metadata. With keep_others, tables outside the selected schemas stay as they are."""
    key = lambda r: (r["PLATFORM"], r["TABLE_PHYSICAL_NAME"].casefold(), (r["COLUMN_PHYSICAL_NAME"] or "").casefold())
    columns, tables = {}, {}
    for r in current:
        columns[key(r)] = r
        tables.setdefault(key(r)[:2], r)
    out = []
    for r in new:
        r = dict(r)
        for old, fields in ((columns.get(key(r)), ("COLUMN_LOGICAL_NAME", "COLUMN_DESCRIPTION")),
                            (tables.get(key(r)[:2]), ("TABLE_LOGICAL_NAME", "TABLE_DESCRIPTION"))):
            for field in fields if old else ():
                r[field] = r.get(field) or old[field]
        out.append(r)
    if keep_others:
        chosen = {(c.casefold(), s.casefold()) for c, schemas in selection.items() for s in schemas}
        out = [r for r in current if r["PLATFORM"] != "DATABRICKS" or _schema_of(r["TABLE_PHYSICAL_NAME"]) not in chosen] + out
    return out


def changes(current: list[dict], new: list[dict]) -> dict:
    """What an import adds, removes and retypes, by name."""
    old, now = Catalog.from_rows(current, "current"), Catalog.from_rows(new, "new")
    before = {(t.id.casefold(), c.name.casefold()): c.data_type for t in old.tables for c in t.columns}
    after = {(t.id.casefold(), c.name.casefold()): c.data_type for t in now.tables for c in t.columns}
    now_ids, old_ids = {t.id.casefold() for t in now.tables}, {t.id.casefold() for t in old.tables}
    return dict(removed_tables=sorted(t.name for t in old.tables if t.id.casefold() not in now_ids),
                added_tables=sum(i not in old_ids for i in now_ids),
                added_columns=len(after.keys() - before.keys()), removed_columns=len(before.keys() - after.keys()),
                retyped_columns=sum((before[k] or "").casefold() != (after[k] or "").casefold()
                                    for k in before.keys() & after.keys()))


def label(selection: dict[str, list[str]]) -> str:
    parts = [f"{c}.{s}" for c, schemas in selection.items() for s in schemas]
    return "Unity Catalog: " + ", ".join(parts[:3]) + (f" and {len(parts) - 3} more" if len(parts) > 3 else "")
