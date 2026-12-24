"""Sign-off: freeze an agreed version of a target table's mapping, and show what changed since.

A sign-off stores a snapshot of every field's settled decision and the table rules, numbered per
table. Later decisions don't touch it. Comparing the latest snapshot with the current state says
whether the agreed version still holds, and which fields need another look if it doesn't.
"""
from __future__ import annotations

import json

from .catalog import Table
from .feedback import display_table
from .quality import describe as rules_text, summary as rules_summary
from .table_rules import for_display, join_text
from .text import same_type
from .value_maps import summary as map_summary

COMPARED = ("status", "source", "mapping_type", "transformation", "extra_sources", "data_type", "value_map", "quality")
LABELS = dict(status="status", source="source", mapping_type="mapping type", transformation="load rule",
              extra_sources="other sources", data_type="target type", value_map="value mapping",
              quality="quality rules")
FIELD_COLUMNS = ["target_column", "data_type", "status", "source_table", "source_column", "mapping_type",
                 "transformation", "additional_sources", "value_mapping", "quality_rules", "reviewer", "notes", "decided_at"]
VALUE_COLUMNS = ["target_column", "source_value", "target_value", "other_values"]
MAX_NOTE = 1000


def snapshot(target: Table, statuses: dict, rules: dict | None, value_maps: dict | None = None,
             quality: dict | None = None) -> dict:
    """The table's current mapping as it would be frozen: one entry per target column, and the rules."""
    fields = []
    for column in target.columns:
        row = statuses.get((target.id, column.name)) or {}
        fields.append(dict(column=column.name, data_type=column.data_type or "", status=row.get("status", "todo"),
                           source_table=display_table(row["source_table"]) if row.get("source_table") else "",
                           source_column=row.get("source_column") or "", mapping_type=row.get("mapping_type", ""),
                           transformation=row.get("transformation", ""),
                           extra_sources=[x for x in (row.get("extra_sources") or "").split("|") if x],
                           reviewer=row.get("reviewer", ""), note=row.get("note", ""),
                           decided_at=row.get("created_at", ""), decision_id=row.get("id"),
                           value_map=_frozen_map((value_maps or {}).get((target.id, column.name))),
                           quality=_frozen_rules((quality or {}).get((target.id, column.name)))))
    counts = {s: sum(f["status"] == s for f in fields) for s in ("mapped", "no_source", "needs_research", "todo")}
    return dict(table=target.name, fields=fields, rules=for_display(rules), counts=counts)


def _frozen_map(value_map: dict | None) -> dict | None:
    if not value_map or not value_map.get("entries"):
        return None
    return dict(entries=value_map["entries"], default_kind=value_map.get("default_kind", "null"),
                default_value=value_map.get("default_value", ""))


def _frozen_rules(rules: dict | None) -> dict | None:
    if not rules:
        return None
    return {k: v for k, v in rules.items() if k not in ("author", "created_at", "versions")}


def _view(field: dict) -> dict:
    source = f"{field['source_table']}.{field['source_column']}".strip(".") if field["source_table"] else ""
    value_map = field.get("value_map")  # snapshots before value mappings have none
    return dict(status=field["status"], source=source, mapping_type=field["mapping_type"],
                transformation=field["transformation"], extra_sources=", ".join(field["extra_sources"]),
                data_type=field["data_type"], value_map=json.dumps(value_map, sort_keys=True) if value_map else "",
                value_map_text=map_summary(value_map),
                quality=json.dumps(field.get("quality"), sort_keys=True) if field.get("quality") else "",
                quality_text=rules_summary(field.get("quality")))


def compare(old: dict, new: dict) -> dict:
    """What differs between two snapshots of a table, field by field, and in the rules."""
    before = {f["column"]: f for f in old["fields"]}
    after = {f["column"]: f for f in new["fields"]}
    changes = []
    for name in list(after) + [n for n in before if n not in after]:
        if name not in before:
            changes.append(dict(column=name, change="added", what=[], before=None, after=_view(after[name])))
        elif name not in after:
            changes.append(dict(column=name, change="removed", what=[], before=_view(before[name]), after=None))
        else:
            a, b = _view(before[name]), _view(after[name])
            what = [k for k in COMPARED if not (same_type(a[k], b[k]) if k == "data_type" else a[k] == b[k])]
            if what:
                changes.append(dict(column=name, change="changed", what=[LABELS[k] for k in what], before=a, after=b))
    rules_changed = (old.get("rules") or None) != (new.get("rules") or None)
    return dict(fields=changes, rules_changed=rules_changed, rules_before=old.get("rules"),
                rules_after=new.get("rules"), changed=bool(changes or rules_changed))


def describe(change: dict) -> str:
    """One line a reviewer can read: what happened to a field since the version it is compared with."""
    name = change["column"]
    if change["change"] == "added":
        return f"{name} is new in the target metadata."
    if change["change"] == "removed":
        return f"{name} is no longer in the target metadata."
    parts = []
    for label in change["what"]:
        key = next(k for k, v in LABELS.items() if v == label)
        if key in ("value_map", "quality"):
            old, new = change["before"][f"{key}_text"] or "none", change["after"][f"{key}_text"] or "none"
            parts.append(f"{label} changed ({old})" if old == new else f"{label} {old} → {new}")
            continue
        old, new = change["before"][key] or "none", change["after"][key] or "none"
        if key in ("status", "mapping_type"):
            old, new = old.replace("_", " "), new.replace("_", " ")
        parts.append(f"{label} {old} → {new}")
    return f"{name}: " + "; ".join(parts) + "."


def field_rows(snap: dict) -> list[dict]:
    return [dict(target_column=f["column"], data_type=f["data_type"], status=f["status"].replace("_", " "),
                 source_table=f["source_table"], source_column=f["source_column"], mapping_type=f["mapping_type"],
                 transformation=f["transformation"], additional_sources=", ".join(f["extra_sources"]),
                 value_mapping=map_summary(f.get("value_map")), quality_rules=rules_text(f.get("quality")),
                 reviewer=f["reviewer"], notes=f["note"],
                 decided_at=f["decided_at"]) for f in snap["fields"]]


def value_rows(snap: dict) -> list[dict]:
    """Every frozen value mapping, one row per source value."""
    return [dict(target_column=f["column"], source_value=e["source"], target_value=e["target"],
                 other_values=map_summary(f["value_map"]).split(", ", 1)[1])
            for f in snap["fields"] if f.get("value_map") for e in f["value_map"]["entries"]]


def info_rows(signoff: dict) -> list[dict]:
    snap, rules = signoff["snapshot"], signoff["snapshot"].get("rules")
    rows = [("Target table", snap["table"]), ("Version", signoff["version"]), ("Signed off by", signoff["signed_by"]),
            ("Signed off at", signoff["created_at"]), ("Note", signoff["note"]),
            ("Fields", len(snap["fields"])), ("Mapped", snap["counts"]["mapped"]),
            ("No source", snap["counts"]["no_source"])]
    if rules:
        rows += [("Driving table", f"{rules['driving_table']} AS {rules['driving_alias']}"),
                 ("Joins", join_text(rules)), ("Filters", rules["filters"]),
                 ("Key columns", ", ".join(rules["key_columns"])), ("Keep on duplicates", rules["dedup_order"]),
                 ("One row per", rules["grain"]), ("Rule notes", rules["notes"])]
    return [dict(item=k, value=v) for k, v in rows]
