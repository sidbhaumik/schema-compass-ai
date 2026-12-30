"""Project backups: one zip with everything a project holds, which restores as a new project on any server.

A backup is a file people keep and send around, so restoring treats it like any other upload. The decision log
travels as JSON, never as a database file, and every value is checked before it is stored: rules in it end up in
SQL that data checks run. Two things stay out: the notification webhook, which lets anyone post to the channel,
and the people the project is shared with, who may not exist on the other server.
"""
from __future__ import annotations

import csv
import io
import json
import re
import shutil
import sqlite3
import tempfile
import zipfile
import zlib
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from . import __version__
from .feedback import FeedbackStore
from .table_rules import ALIAS, JOIN_TYPES
from .unity import MAX_CATALOGS, MAX_SCHEMAS, check_name
from .value_maps import normalize as clean_value_map
from .workspace import Project, Workspace, normalize_metadata, read_table_file

FORMAT = 1
MAX_BACKUP = 100 * 1024 * 1024        # the zip
MAX_UNPACKED = 400 * 1024 * 1024
MAX_FILES = 2_000
SIDES = ("source", "target")
TABLES = ("decisions", "comments", "assignments", "table_rules", "value_maps", "quality_rules", "signoffs", "check_runs")
_TIME = re.compile(r"\d{4}-\d\d-\d\dT[0-9:.]{5,15}(Z|[+-]\d\d:\d\d)?")
_DAMAGED = "This backup is damaged or was changed by hand: "


# ------------------------------------------------------------------ create
def _dump_decisions(path: Path) -> dict[str, list[dict]]:
    store = FeedbackStore(path)  # brings an older log up to date first
    with closing(store._connect()) as db:
        db.execute("BEGIN")  # one consistent view of every table
        return {t: [dict(r) for r in db.execute(f"SELECT * FROM {t} ORDER BY id")] for t in TABLES}


def create(project: Project) -> bytes:
    meta = project.meta
    kept = {k: meta[k] for k in ("name", "description", "sample", "examples", "source_unity", "target_unity") if k in meta}
    for side in SIDES:
        for kind in ("report", "profile_report"):
            report = meta.get(f"{side}_{kind}") or {}
            kept[f"{side}_{kind}"] = {k: report[k] for k in ("file", "uploaded_at") if k in report}
    manifest = dict(format=FORMAT, app="schema-compass", app_version=__version__,
                    created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"), project=kept)
    files: dict[str, bytes] = {"backup.json": json.dumps(manifest, indent=2).encode()}
    paths = [project.path(s) for s in SIDES] + [project.profile_path(s) for s in SIDES] + [project.root / "audit.log"]
    files.update((p.name, p.read_bytes()) for p in paths if p.exists())
    files.update((f"knowledge/{p.name}", p.read_bytes()) for p in sorted(project.knowledge_dir.glob("*")) if p.is_file())
    log = project.root / "feedback.db"
    if log.exists():
        files["decisions.json"] = json.dumps(_dump_decisions(log)).encode()
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    if buffer.tell() > MAX_BACKUP or sum(map(len, files.values())) > MAX_UNPACKED or len(files) > MAX_FILES:
        raise ValueError("This project is too large for a backup file. Copy its folder from the server's storage instead.")
    return buffer.getvalue()


# ------------------------------------------------------------------ check
def _need(ok, what: str):
    if not ok:
        raise ValueError(_DAMAGED + what)


def _str(value, what: str, limit: int = 20_000) -> str:
    _need(isinstance(value, str) and len(value) <= limit, f"{what} isn't text.")
    return value


def _strings(value, what: str) -> list[str]:
    _need(isinstance(value, list), f"{what} isn't a list.")
    return [_str(v, what) for v in value]


def _dict(value, what: str) -> dict:
    _need(isinstance(value, dict), f"{what} can't be read.")
    return value


def _whole(value, what: str) -> int:
    _need(isinstance(value, int) and not isinstance(value, bool) and 0 <= value < 2**53, f"{what} isn't a whole number.")
    return value


def _number(value, what: str):
    _need(value is None or isinstance(value, (int, float)) and not isinstance(value, bool), f"{what} isn't a number.")
    return value


def _json(data, what: str):
    try:
        return json.loads(data)
    except (ValueError, RecursionError):
        raise ValueError(f"{_DAMAGED}{what} can't be read.") from None


def _quality(rules: dict) -> dict:
    """Quality rules by shape. Their limits aren't checked against a type, because old versions may predate it."""
    if not rules:
        return {}
    length = rules.get("max_length")
    return dict(required=bool(rules.get("required")), unique=bool(rules.get("unique")),
                allowed=_strings(rules.get("allowed") or [], "An allowed value"),
                **{k: _str(rules.get(k) or "", "A quality rule") for k in ("pattern", "min", "max", "note")},
                max_length=None if length is None else _whole(length, "A maximum length"))


def _values(value_map: dict) -> dict:
    entries = value_map.get("entries") or []
    _need(isinstance(entries, list) and all(isinstance(e, dict) for e in entries), "a value mapping can't be read.")
    return clean_value_map(entries, _str(value_map.get("default_kind") or "null", "A value mapping"),
                           value_map.get("default_value"))


def _rules(rules: dict) -> dict:
    """Table rules by shape. Names aren't checked against the metadata: the app already warns about missing ones."""
    joins = rules.get("joins") or []
    _need(isinstance(joins, list) and all(isinstance(j, dict) for j in joins), "a join can't be read.")
    out = dict(driving_table=_str(rules.get("driving_table"), "A driving table"), driving_alias=rules.get("driving_alias"),
               joins=[dict(table=_str(j.get("table"), "A joined table"), alias=j.get("alias"), type=j.get("type"),
                           on=_str(j.get("on"), "A join")) for j in joins],
               key_columns=_strings(rules.get("key_columns") or [], "A key column"),
               **{k: _str(rules.get(k) or "", "A table rule") for k in ("filters", "dedup_order", "grain", "notes")})
    for alias in [out["driving_alias"]] + [j["alias"] for j in out["joins"]]:
        _need(isinstance(alias, str) and ALIAS.match(alias), "a table alias isn't valid.")
    _need(all(j["type"] in JOIN_TYPES for j in out["joins"]), "a join type isn't valid.")
    return out


def _snapshot(snapshot: dict) -> dict:
    fields = snapshot.get("fields")
    _need(isinstance(fields, list), "a signed-off version can't be read.")
    out = []
    for f in fields:
        f = _dict(f, "a signed-off field")
        out.append(dict({k: _str(f.get(k) or "", "A signed-off field") for k in (
            "column", "data_type", "status", "source_table", "source_column", "mapping_type", "transformation", "reviewer",
            "note", "decided_at")}, extra_sources=_strings(f.get("extra_sources") or [], "Another source"),
            decision_id=f["decision_id"] if isinstance(f.get("decision_id"), int) else None,
            value_map=_values(_dict(f["value_map"], "a value mapping")) if f.get("value_map") else None,
            quality=_quality(_dict(f["quality"], "a quality rule")) if f.get("quality") else None))
    counts = _dict(snapshot.get("counts") or {}, "a signed-off version")
    return dict(table=_str(snapshot.get("table") or "", "A signed-off table"), fields=out,
                rules=_rules(_dict(snapshot["rules"], "a table rule")) if snapshot.get("rules") else None,
                counts={str(k): _whole(v, "A count") for k, v in counts.items()})


def _check_run(result: dict) -> dict:
    results = result.get("results") or []
    _need(isinstance(results, list), "a data check can't be read.")
    out = []
    for r in results:
        r = _dict(r, "a data check")
        out.append(dict(column=None if r.get("column") is None else _str(r["column"], "A checked column"),
                        rule=_str(r.get("rule"), "A data check"), label=_str(r.get("label"), "A data check"),
                        failing=_whole(r.get("failing"), "A row count"),
                        **({"key": _strings(r["key"], "A key column")} if r.get("key") else {})))
    return dict(rows=_whole(result.get("rows"), "A row count"), results=out, failed=sum(bool(r["failing"]) for r in out),
                passed=not any(r["failing"] for r in out), fingerprint=_str(result.get("fingerprint") or "", "A data check"),
                sql=_str(result.get("sql") or "", "A data check", 1_000_000))


_STORED_JSON = {("table_rules", "rules"): _rules, ("value_maps", "value_map"): _values, ("quality_rules", "rules"): _quality,
                ("signoffs", "snapshot"): _snapshot, ("check_runs", "result"): _check_run}


def _load_decisions(path: Path, tables: dict):
    """Write a backed-up decision log into a new, empty one."""
    store = FeedbackStore(path)
    try:
        with closing(store._connect()) as db, db:
            for table in TABLES:
                columns = [r[1] for r in db.execute(f"PRAGMA table_info({table})")]
                rows = tables.get(table) or []
                _need(isinstance(rows, list), "the decision log can't be read.")
                for row in rows:
                    row = _dict(row, "the decision log")
                    values = {}
                    for column in (c for c in columns if c in row):  # columns this version doesn't know are left out
                        value = row[column]
                        if column in ("id", "version"):
                            value = _whole(value, f"A {column}")
                        elif column == "confidence":
                            value = _number(value, "A confidence")
                        elif column == "created_at":
                            _need(isinstance(value, str) and _TIME.fullmatch(value), "a date isn't valid.")
                        elif (table, column) in _STORED_JSON:
                            value = json.dumps(_STORED_JSON[table, column](_dict(_json(value, "a rule"), "a rule")))
                        else:
                            value = _str(value, f"The {column.replace('_', ' ')}")
                        values[column] = value
                    _need(values, "the decision log has an empty row.")
                    db.execute(f"INSERT INTO {table}({', '.join(values)}) VALUES ({', '.join('?' * len(values))})",
                               tuple(values.values()))
    except (sqlite3.Error, OverflowError, TypeError):
        raise ValueError(_DAMAGED + "the decision log can't be read.") from None


def _profiles(data: bytes) -> dict[str, dict]:
    out = {}
    for key, p in _dict(_json(data, "the column profiles"), "the column profiles").items():
        p = _dict(p, "a column profile")
        out[key] = dict({k: _number(p.get(k), "A column profile") for k in ("row_count", "null_pct", "distinct_count")},
                        **{k: _str(p.get(k) or "", "A column profile") for k in ("min_value", "max_value")},
                        samples=_strings(p.get("samples") or [], "An example value"))
    return out


def _activity(data: bytes) -> str:
    lines = []
    for line in data.decode("utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        entry = _dict(_json(line, "the activity log"), "the activity log")
        _need(isinstance(entry.get("at"), str) and _TIME.fullmatch(entry["at"]), "a date isn't valid.")
        for key in ("user", "action"):
            _str(entry.get(key), "The activity log")
        _need(all(v is None or isinstance(v, (str, int, float)) for v in entry.values()), "the activity log can't be read.")
        lines.append(json.dumps(entry))
    return "".join(line + "\n" for line in lines)


def _read(data: bytes) -> tuple[dict, dict[str, bytes]]:
    """The manifest and the files a backup may hold. Anything else in the zip is ignored."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = [e for e in archive.infolist() if not e.is_dir()]
            if "backup.json" not in {e.filename for e in entries}:
                raise ValueError("This isn't a Schema Compass backup. Choose a file made with Download backup.")
            if len(entries) > MAX_FILES or sum(e.file_size for e in entries) > MAX_UNPACKED:
                raise ValueError("This backup is too large to restore.")
            known = {"backup.json", "decisions.json", "audit.log"} | {f"{s}_{k}" for s in SIDES
                                                                      for k in ("metadata.csv", "profile.json")}
            files = {e.filename: archive.read(e) for e in entries
                     if e.filename in known or re.fullmatch(r"knowledge/[^/\\]+", e.filename)}
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, EOFError, OSError, zlib.error):
        raise ValueError("This isn't a zip file Schema Compass can read. Choose a file made with Download backup.") from None
    manifest = _dict(_json(files.pop("backup.json"), "its description"), "its description")
    _need(manifest.get("app") == "schema-compass" and isinstance(manifest.get("format"), int), "its description can't be read.")
    if manifest["format"] > FORMAT:
        raise ValueError(f"This backup was made by a newer version of Schema Compass ({manifest.get('app_version')}). "
                         "Update this server first.")
    _need(isinstance(manifest.get("created_at"), str) and _TIME.fullmatch(manifest["created_at"]), "its date isn't valid.")
    _dict(manifest.get("project"), "its description")
    return manifest, files


# ------------------------------------------------------------------ restore
def _fill(project: Project, manifest: dict, files: dict[str, bytes], by: str):
    saved, meta = manifest["project"], project.meta
    for side in SIDES:
        label = lambda kind: _dict(saved.get(f"{side}_{kind}") or {}, "its description")
        if f"{side}_metadata.csv" in files:
            rows, report = normalize_metadata(read_table_file("metadata.csv", files[f"{side}_metadata.csv"]))
            unity = {check_name(_str(c, "A catalog")): [check_name(s) for s in _strings(v, "A schema")]
                     for c, v in _dict(saved.get(f"{side}_unity") or {}, "its description").items()}
            _need(len(unity) <= MAX_CATALOGS and all(len(v) <= MAX_SCHEMAS for v in unity.values()), "it lists too many schemas.")
            project._save_metadata(side, rows, report, _str(label("report").get("file") or "from a backup", "A file name"), unity)
            report["uploaded_at"] = label("report").get("uploaded_at") or manifest["created_at"]
            _need(isinstance(report["uploaded_at"], str) and _TIME.fullmatch(report["uploaded_at"]), "a date isn't valid.")
        if f"{side}_profile.json" in files:
            profiles = _profiles(files[f"{side}_profile.json"])
            project.profile_path(side).write_text(json.dumps(profiles), encoding="utf-8")
            when = label("profile_report").get("uploaded_at") or manifest["created_at"]
            _need(isinstance(when, str) and _TIME.fullmatch(when), "a date isn't valid.")
            meta[f"{side}_profile_report"] = dict(
                columns=len(profiles), unmatched=0, unmatched_examples=[], with_samples=sum(bool(p["samples"]) for p in profiles.values()),
                file=_str(label("profile_report").get("file") or "from a backup", "A file name"), uploaded_at=when)
    for name in sorted(n for n in files if n.startswith("knowledge/")):
        project.add_knowledge(name.split("/", 1)[1], files[name])
    if "decisions.json" in files:
        _load_decisions(project.root / "feedback.db", _dict(_json(files["decisions.json"], "the decision log"), "the decision log"))
    if "audit.log" in files:
        (project.root / "audit.log").write_text(_activity(files["audit.log"]), encoding="utf-8")
    if saved.get("sample"):
        meta["sample"] = _str(saved["sample"], "A sample", 100)
    if saved.get("examples"):
        _need(isinstance(saved["examples"], list), "its description can't be read.")
        meta["examples"] = [{k: _str(_dict(e, "an example").get(k) or "", "An example") for k in ("table", "column", "what")}
                            for e in saved["examples"]]
    meta["restored"] = dict(backup_made_at=manifest["created_at"], by=by)
    project.save_meta()


def restore(workspace: Workspace, data: bytes, *, owner: str | None = None, by: str = "") -> Project:
    """Create a new project from a backup. Nothing appears in the workspace unless all of it can be read."""
    manifest, files = _read(data)
    saved = manifest["project"]
    name = _str(saved.get("name"), "The project's name").strip()[:80]
    with tempfile.TemporaryDirectory(dir=workspace.home, prefix=".restore-") as folder:
        draft = Workspace(folder).create(name, _str(saved.get("description") or "", "The description")[:500], owner=owner)
        try:
            _fill(draft, manifest, files, by)
        except (KeyError, TypeError, AttributeError, csv.Error) as error:
            raise ValueError(_DAMAGED + "part of it can't be read.") from error
        root = workspace.home / "projects" / draft.id
        shutil.move(str(draft.root), root)
    try:
        # project.json goes last: durable storage then never lists a project whose other files are missing
        for path in sorted((p for p in root.rglob("*") if p.is_file()), key=lambda p: p.name == "project.json"):
            workspace.sync(path)
    except Exception:
        shutil.rmtree(root, ignore_errors=True)
        raise
    return workspace.get(draft.id)
