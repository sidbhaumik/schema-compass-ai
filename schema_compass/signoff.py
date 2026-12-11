"""Sign-off: freeze an agreed version of a target table's mapping, and show what changed since.

A sign-off stores a snapshot of every field's settled decision and the table rules, numbered per
table. Later decisions don't touch it. Comparing the latest snapshot with the current state says
whether the agreed version still holds, and which fields need another look if it doesn't.
"""
from __future__ import annotations

from .catalog import Table
from .feedback import display_table
from .table_rules import for_display, join_text

COMPARED = ("status", "source", "mapping_type", "transformation", "extra_sources", "data_type")
LABELS = dict(status="status", source="source", mapping_type="mapping type", transformation="load rule",
              extra_sources="other sources", data_type="target type")
FIELD_COLUMNS = ["target_column", "data_type", "status", "source_table", "source_column", "mapping_type",
                 "transformation", "additional_sources", "reviewer", "notes", "decided_at"]
MAX_NOTE = 1000


def snapshot(target: Table, statuses: dict, rules: dict | None) -> dict:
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
                           decided_at=row.get("created_at", ""), decision_id=row.get("id")))
    counts = {s: sum(f["status"] == s for f in fields) for s in ("mapped", "no_source", "needs_research", "todo")}
    return dict(table=target.name, fields=fields, rules=for_display(rules), counts=counts)


def _view(field: dict) -> dict:
    source = f"{field['source_table']}.{field['source_column']}".strip(".") if field["source_table"] else ""
    return dict(status=field["status"], source=source, mapping_type=field["mapping_type"],
                transformation=field["transformation"], extra_sources=", ".join(field["extra_sources"]),
                data_type=field["data_type"])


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
            what = [k for k in COMPARED if a[k] != b[k]]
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
        old, new = change["before"][key] or "none", change["after"][key] or "none"
        if key in ("status", "mapping_type"):
            old, new = old.replace("_", " "), new.replace("_", " ")
        parts.append(f"{label} {old} → {new}")
    return f"{name}: " + "; ".join(parts) + "."


def field_rows(snap: dict) -> list[dict]:
    return [dict(target_column=f["column"], data_type=f["data_type"], status=f["status"].replace("_", " "),
                 source_table=f["source_table"], source_column=f["source_column"], mapping_type=f["mapping_type"],
                 transformation=f["transformation"], additional_sources=", ".join(f["extra_sources"]),
                 reviewer=f["reviewer"], notes=f["note"], decided_at=f["decided_at"]) for f in snap["fields"]]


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
