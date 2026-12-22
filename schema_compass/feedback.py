"""Append-only SME decision log. Decisions feed back into ranking as evidence."""
from __future__ import annotations

import csv
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from .export import safe_cell
from .knowledge import Evidence

DECISIONS = ("approved", "rejected", "needs_research", "no_source")
# How an approved source becomes the target, and why a target with no source is still filled.
MAPPING_TYPES = {
    "approved": ("direct", "transformed", "lookup", "combined"),
    "no_source": ("not_populated", "constant", "generated", "derived"),
}
STATUS = {"approved": "mapped", "no_source": "no_source", "needs_research": "needs_research"}
MAX_EXTRA_SOURCES = 10

SCHEMA = """
CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY,
    target_table TEXT NOT NULL, target_column TEXT NOT NULL DEFAULT '',
    source_table TEXT NOT NULL DEFAULT '', source_column TEXT NOT NULL DEFAULT '',
    decision TEXT NOT NULL CHECK (decision IN ('approved', 'rejected', 'needs_research', 'no_source')),
    confidence REAL, reviewer TEXT NOT NULL, note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    mapping_type TEXT NOT NULL DEFAULT '', transformation TEXT NOT NULL DEFAULT '',
    extra_sources TEXT NOT NULL DEFAULT '',
    target_datatype TEXT NOT NULL DEFAULT '', source_datatype TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS decisions_pair ON decisions(target_table, target_column, source_table, source_column, id);
CREATE TABLE IF NOT EXISTS comments (
    id INTEGER PRIMARY KEY,
    target_table TEXT NOT NULL, target_column TEXT NOT NULL DEFAULT '',
    author TEXT NOT NULL, body TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS comments_field ON comments(target_table, target_column, id);
CREATE TABLE IF NOT EXISTS assignments (
    id INTEGER PRIMARY KEY,
    target_table TEXT NOT NULL, target_column TEXT NOT NULL DEFAULT '',
    assignee TEXT NOT NULL DEFAULT '', assigned_by TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS assignments_field ON assignments(target_table, target_column, id);
CREATE TABLE IF NOT EXISTS table_rules (
    id INTEGER PRIMARY KEY,
    target_table TEXT NOT NULL, rules TEXT NOT NULL, author TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS table_rules_table ON table_rules(target_table, id);
CREATE TABLE IF NOT EXISTS signoffs (
    id INTEGER PRIMARY KEY,
    target_table TEXT NOT NULL, version INTEGER NOT NULL, signed_by TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '', snapshot TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (target_table, version)
);
CREATE TABLE IF NOT EXISTS value_maps (
    id INTEGER PRIMARY KEY,
    target_table TEXT NOT NULL, target_column TEXT NOT NULL, value_map TEXT NOT NULL, author TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS value_maps_field ON value_maps(target_table, target_column, id);
CREATE TABLE IF NOT EXISTS quality_rules (
    id INTEGER PRIMARY KEY,
    target_table TEXT NOT NULL, target_column TEXT NOT NULL, rules TEXT NOT NULL, author TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS quality_rules_field ON quality_rules(target_table, target_column, id);
CREATE TABLE IF NOT EXISTS check_runs (
    id INTEGER PRIMARY KEY,
    target_table TEXT NOT NULL, run_by TEXT NOT NULL, result TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS check_runs_table ON check_runs(target_table, id);
"""
MAX_COMMENT = 2000
MAX_ASSIGNEE = 120
ADDED_COLUMNS = ("target_datatype", "source_datatype")
COLUMNS = ("id, target_table, target_column, source_table, source_column, decision, confidence, reviewer, note, "
           "created_at")

LATEST = """
SELECT d.* FROM decisions d
WHERE d.id = (SELECT max(e.id) FROM decisions e
              WHERE e.target_table = d.target_table AND e.target_column = d.target_column
                AND e.source_table = d.source_table AND e.source_column = d.source_column)
"""


def display_table(table_id: str) -> str:
    """Decisions store table ids ("SNOWFLAKE:db.schema.table"); people and S2T sheets use the name."""
    return table_id.split(":", 1)[1] if ":" in table_id else table_id


class FeedbackStore:
    def __init__(self, path: str | Path, on_write=None):
        self.path = Path(path)
        self.on_write = on_write
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db, db:
            self._migrate(db)
            db.executescript(SCHEMA)
            have = {r[1] for r in db.execute("PRAGMA table_info(decisions)")}
            for column in ADDED_COLUMNS:  # columns added after v1.4.0
                if column not in have:
                    db.execute(f"ALTER TABLE decisions ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
        self._cache = None

    @staticmethod
    def _migrate(db):
        """Bring a decision log from before v1.4 up to date: allow "no_source" and add the load-rule fields."""
        row = db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='decisions'").fetchone()
        if row is None or "no_source" in row[0]:
            return
        db.execute("ALTER TABLE decisions RENAME TO decisions_v1")
        db.execute("DROP INDEX IF EXISTS decisions_pair")
        db.executescript(SCHEMA)
        db.execute(f"INSERT INTO decisions({COLUMNS}) SELECT {COLUMNS} FROM decisions_v1")
        db.execute("DROP TABLE decisions_v1")

    def _connect(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        return db

    def record(self, *, target_table: str, target_column: str | None, source_table: str = "",
               source_column: str | None = None, decision: str, reviewer: str, note: str = "",
               confidence: float | None = None, mapping_type: str = "", transformation: str = "",
               extra_sources: list[str] | tuple[str, ...] = (), target_datatype: str = "",
               source_datatype: str = "") -> int:
        if not reviewer.strip():
            raise ValueError("Reviewer is required.")
        if decision not in DECISIONS:
            raise ValueError("Decision must be approved, rejected, needs_research or no_source.")
        if decision == "no_source":
            if source_table or source_column:
                raise ValueError("A no-source decision can't name a source.")
        elif not source_table:
            raise ValueError("Choose a source.")
        mapping_type = (mapping_type or "").strip()
        if mapping_type and mapping_type not in MAPPING_TYPES.get(decision, ()):
            allowed = ", ".join(MAPPING_TYPES.get(decision, ())) or "none"
            raise ValueError(f"Mapping type for {decision.replace('_', ' ')} must be one of: {allowed}.")
        extras = [e.strip() for e in extra_sources if e and e.strip()]
        if extras and decision != "approved":
            raise ValueError("Additional sources only apply to an approved mapping.")
        if len(extras) > MAX_EXTRA_SOURCES:
            raise ValueError(f"At most {MAX_EXTRA_SOURCES} additional sources.")
        with closing(self._connect()) as db, db:
            cursor = db.execute(
                "INSERT INTO decisions(target_table, target_column, source_table, source_column, decision, "
                "confidence, reviewer, note, mapping_type, transformation, extra_sources, target_datatype, "
                "source_datatype) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (target_table, target_column or "", source_table or "", source_column or "", decision,
                 confidence, reviewer.strip(), note.strip(), mapping_type, transformation.strip(),
                 "|".join(extras), target_datatype or "", source_datatype or ""))
            self._cache = None
            review_id = cursor.lastrowid
        if self.on_write:
            self.on_write(self.path)
        return review_id

    def latest(self) -> list[dict]:
        if self._cache is None:
            with closing(self._connect()) as db:
                self._cache = [dict(r) for r in db.execute(LATEST + " ORDER BY d.id")]
        return self._cache

    def history(self, limit: int = 200) -> list[dict]:
        with closing(self._connect()) as db:
            return [dict(r) for r in db.execute("SELECT * FROM decisions ORDER BY id DESC LIMIT ?", (limit,))]

    def evidence(self, target_table: str, target_column: str | None, source_table: str,
                 source_column: str | None) -> list[Evidence]:
        found = []
        for row in self.latest():
            if (row["target_table"], row["target_column"], row["source_table"], row["source_column"]) != \
                    (target_table, target_column or "", source_table, source_column or ""):
                continue
            if row["decision"] == "approved":
                found.append(Evidence("feedback", 1.0, f"Approved by {row['reviewer']}.",
                                      f"review #{row['id']} ({row['created_at'][:10]})", row["note"]))
            elif row["decision"] == "rejected":
                found.append(Evidence("feedback", -1.0, f"Rejected by {row['reviewer']}.",
                                      f"review #{row['id']} ({row['created_at'][:10]})", row["note"]))
        return found

    def field_statuses(self) -> dict[tuple[str, str], dict]:
        """The current decision for each target field (or table), keyed by (target table id, column).

        Each source pair keeps only its latest decision. Of those, rejections are ignored and the most
        recent remaining one is the field's status: approved means "mapped", then "no_source" or
        "needs_research". A field with only rejections, or none, has no entry (still to do)."""
        current: dict[tuple[str, str], dict] = {}
        for row in self.latest():
            if row["decision"] == "rejected":
                continue
            key = (row["target_table"], row["target_column"])
            if key not in current or row["id"] > current[key]["id"]:
                current[key] = row
        return {k: dict(v, status=STATUS[v["decision"]]) for k, v in current.items()}

    # ------------------------------------------------------- discussion
    def _write(self, table: str, values: dict) -> dict:
        names = ", ".join(values)
        with closing(self._connect()) as db, db:
            cursor = db.execute(f"INSERT INTO {table}({names}) VALUES ({', '.join('?' * len(values))})",
                                tuple(values.values()))
            row = dict(db.execute(f"SELECT * FROM {table} WHERE id = ?", (cursor.lastrowid,)).fetchone())
        if self.on_write:
            self.on_write(self.path)
        return row

    def add_comment(self, *, target_table: str, target_column: str | None, author: str, body: str) -> dict:
        """Append a comment to a target field's discussion. Comments are never edited or deleted."""
        body, author = (body or "").strip(), (author or "").strip()
        if not author:
            raise ValueError("Your name is required.")
        if not body:
            raise ValueError("Write a comment first.")
        if len(body) > MAX_COMMENT:
            raise ValueError(f"Comments are limited to {MAX_COMMENT} characters.")
        return self._write("comments", dict(target_table=target_table, target_column=target_column or "",
                                            author=author, body=body))

    def comments(self, target_table: str, target_column: str | None) -> list[dict]:
        with closing(self._connect()) as db:
            return [dict(r) for r in db.execute(
                "SELECT * FROM comments WHERE target_table = ? AND target_column = ? ORDER BY id",
                (target_table, target_column or ""))]

    def comment_summary(self) -> dict[tuple[str, str], dict]:
        """Per field: how many comments, and the latest one."""
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT c.*, n.total FROM comments c JOIN (SELECT target_table, target_column, count(*) AS total, "
                "max(id) AS last FROM comments GROUP BY target_table, target_column) n ON c.id = n.last")
            return {(r["target_table"], r["target_column"]): dict(r) for r in rows}

    def assign(self, *, target_table: str, target_column: str | None, assignee: str, assigned_by: str) -> dict:
        """Assign a field to someone (an empty assignee clears it). The history is kept."""
        assignee, assigned_by = (assignee or "").strip(), (assigned_by or "").strip()
        if not assigned_by:
            raise ValueError("Your name is required.")
        if len(assignee) > MAX_ASSIGNEE:
            raise ValueError(f"Assignee names are limited to {MAX_ASSIGNEE} characters.")
        return self._write("assignments", dict(target_table=target_table, target_column=target_column or "",
                                               assignee=assignee, assigned_by=assigned_by))

    def assignments(self) -> dict[tuple[str, str], dict]:
        """The current assignee of each assigned field."""
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT a.* FROM assignments a WHERE a.id = (SELECT max(b.id) FROM assignments b "
                "WHERE b.target_table = a.target_table AND b.target_column = a.target_column)")
            return {(r["target_table"], r["target_column"]): dict(r) for r in rows if r["assignee"]}

    # ------------------------------------------------------- table rules
    def save_table_rules(self, *, target_table: str, rules: dict, author: str) -> dict:
        """Save a target table's joins, filters and keys. Earlier versions are kept."""
        author = (author or "").strip()
        if not author:
            raise ValueError("Your name is required.")
        row = self._write("table_rules", dict(target_table=target_table, rules=json.dumps(rules, sort_keys=True),
                                              author=author))
        return dict(row, rules=rules)

    def table_rules(self) -> dict[str, dict]:
        """The current rules of each target table that has any, keyed by target table id."""
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT r.*, n.versions FROM table_rules r JOIN (SELECT target_table, count(*) AS versions, "
                "max(id) AS last FROM table_rules GROUP BY target_table) n ON r.id = n.last")
            return {r["target_table"]: dict(r, rules=json.loads(r["rules"])) for r in rows}

    # ------------------------------------------------------- value mappings
    def save_value_map(self, *, target_table: str, target_column: str, value_map: dict, author: str) -> dict:
        """Save a field's value mapping (an empty list of entries clears it). Earlier versions are kept."""
        author = (author or "").strip()
        if not author:
            raise ValueError("Your name is required.")
        row = self._write("value_maps", dict(target_table=target_table, target_column=target_column,
                                             value_map=json.dumps(value_map), author=author))
        return dict(row, value_map=value_map)

    def value_maps(self) -> dict[tuple[str, str], dict]:
        """The current value mapping of each field that has one, keyed by (target table id, column)."""
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT v.*, n.versions FROM value_maps v JOIN (SELECT target_table, target_column, count(*) AS "
                "versions, max(id) AS last FROM value_maps GROUP BY target_table, target_column) n ON v.id = n.last")
            out = {}
            for r in rows:
                value_map = json.loads(r["value_map"])
                if value_map.get("entries"):
                    out[(r["target_table"], r["target_column"])] = dict(
                        value_map, author=r["author"], created_at=r["created_at"], versions=r["versions"])
            return out

    # ------------------------------------------------------- data quality rules
    def save_quality_rules(self, *, target_table: str, target_column: str, rules: dict, author: str) -> dict:
        """Save a field's data quality rules ({} clears them). Earlier versions are kept."""
        author = (author or "").strip()
        if not author:
            raise ValueError("Your name is required.")
        row = self._write("quality_rules", dict(target_table=target_table, target_column=target_column,
                                                rules=json.dumps(rules), author=author))
        return dict(row, rules=rules)

    def quality_rules(self) -> dict[tuple[str, str], dict]:
        """The current rules of each field that has any, keyed by (target table id, column)."""
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT q.*, n.versions FROM quality_rules q JOIN (SELECT target_table, target_column, count(*) AS "
                "versions, max(id) AS last FROM quality_rules GROUP BY target_table, target_column) n ON q.id = n.last")
            out = {}
            for r in rows:
                rules = json.loads(r["rules"])
                if rules:
                    out[(r["target_table"], r["target_column"])] = dict(
                        rules, author=r["author"], created_at=r["created_at"], versions=r["versions"])
            return out

    # ------------------------------------------------------- data checks
    def save_check_run(self, *, target_table: str, result: dict, run_by: str) -> dict:
        """Record the counts a data check returned. Runs are kept as history."""
        row = self._write("check_runs", dict(target_table=target_table, run_by=(run_by or "").strip() or "unknown",
                                             result=json.dumps(result)))
        return dict(row, result=result)

    def check_runs(self, target_table: str, limit: int = 10) -> list[dict]:
        """A table's most recent check runs, newest first."""
        with closing(self._connect()) as db:
            rows = db.execute("SELECT * FROM check_runs WHERE target_table = ? ORDER BY id DESC LIMIT ?",
                              (target_table, limit)).fetchall()
        return [dict(id=r["id"], run_by=r["run_by"], created_at=r["created_at"], **json.loads(r["result"]))
                for r in rows]

    def latest_check_runs(self) -> dict[str, dict]:
        """The newest check run of each table that has one, keyed by target table id."""
        with closing(self._connect()) as db:
            rows = db.execute("SELECT c.* FROM check_runs c JOIN (SELECT max(id) AS last FROM check_runs "
                              "GROUP BY target_table) n ON c.id = n.last").fetchall()
        return {r["target_table"]: dict(id=r["id"], run_by=r["run_by"], created_at=r["created_at"],
                                        **json.loads(r["result"])) for r in rows}

    # ------------------------------------------------------- sign-off
    def sign_off(self, *, target_table: str, snapshot: dict, signed_by: str, note: str = "") -> dict:
        """Freeze a numbered version of a table's mapping. Versions are never changed or removed."""
        signed_by, note = (signed_by or "").strip(), (note or "").strip()
        if not signed_by:
            raise ValueError("Your name is required.")
        with closing(self._connect()) as db, db:
            version = db.execute("SELECT coalesce(max(version), 0) + 1 FROM signoffs WHERE target_table = ?",
                                 (target_table,)).fetchone()[0]
            cursor = db.execute("INSERT INTO signoffs(target_table, version, signed_by, note, snapshot) "
                                "VALUES (?, ?, ?, ?, ?)", (target_table, version, signed_by, note, json.dumps(snapshot)))
            row = dict(db.execute("SELECT * FROM signoffs WHERE id = ?", (cursor.lastrowid,)).fetchone())
        if self.on_write:
            self.on_write(self.path)
        return dict(row, snapshot=snapshot)

    def signoffs(self, target_table: str) -> list[dict]:
        """A table's signed-off versions, newest first, without their snapshots."""
        with closing(self._connect()) as db:
            return [dict(r) for r in db.execute(
                "SELECT id, target_table, version, signed_by, note, created_at FROM signoffs WHERE target_table = ? "
                "ORDER BY version DESC", (target_table,))]

    def signoff(self, target_table: str, version: int | None = None) -> dict | None:
        """One signed-off version with its snapshot; the latest when no version is given."""
        with closing(self._connect()) as db:
            row = db.execute("SELECT * FROM signoffs WHERE target_table = ? " +
                             ("AND version = ?" if version is not None else "ORDER BY version DESC LIMIT 1"),
                             (target_table, version) if version is not None else (target_table,)).fetchone()
        return dict(dict(row), snapshot=json.loads(row["snapshot"])) if row else None

    def latest_signoffs(self) -> dict[str, dict]:
        """The latest signed-off version of every table that has one, with its snapshot."""
        with closing(self._connect()) as db:
            rows = db.execute("SELECT s.* FROM signoffs s WHERE s.version = (SELECT max(version) FROM signoffs t "
                              "WHERE t.target_table = s.target_table)")
            return {r["target_table"]: dict(dict(r), snapshot=json.loads(r["snapshot"])) for r in rows}

    def s2t_rows(self) -> list[dict]:
        """Every settled field (mapped or confirmed as having no source), one row each."""
        rows = sorted((r for r in self.field_statuses().values() if r["status"] in {"mapped", "no_source"}),
                      key=lambda r: (r["target_table"], r["target_column"]))
        return [dict(zip(S2T_COLUMNS, (
            display_table(r["target_table"]), r["target_column"], display_table(r["source_table"]),
            r["source_column"], r["status"], r["mapping_type"], r["transformation"],
            ", ".join(r["extra_sources"].split("|")) if r["extra_sources"] else "",
            r["confidence"], r["reviewer"], r["note"], r["created_at"]))) for r in rows]

    def export_s2t(self, path: str | Path) -> int:
        """Write every settled field as an S2T sheet, which can be uploaded as a reference document in
        the next project or wave."""
        rows = self.s2t_rows()
        with open(path, "w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(S2T_COLUMNS)
            for r in rows:
                writer.writerow([safe_cell(r[c]) for c in S2T_COLUMNS])
        return len(rows)


S2T_COLUMNS = ["target_table", "target_column", "source_table", "source_column", "status", "mapping_type",
               "transformation", "additional_sources", "confidence", "reviewer", "notes", "decided_at"]
