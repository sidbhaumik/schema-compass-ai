"""FastAPI service and self-service web UI, organized by mapping project."""
from __future__ import annotations

import csv
import hashlib
import io
import re
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError

from . import __version__, backup, unity
from .excel import workbook
from .export import COLUMNS as SHEET_COLUMNS, bulk_requests, result_row, to_csv
from .feedback import MAX_ASSIGNEE, MAX_COMMENT, MAX_EXTRA_SOURCES, S2T_COLUMNS, display_table
from .profiles import profile_key, profile_sql
from .signoff import (FIELD_COLUMNS, MAX_NOTE, VALUE_COLUMNS, compare, describe, field_rows, info_rows, snapshot,
                      value_rows)
from .quality import MAX_ALLOWED, normalize as normalize_quality, suggestions as quality_suggestions, \
    summary as quality_summary
from .value_maps import MAX_ENTRIES, normalize as normalize_values, parse_rows as value_rows_from, \
    summary as map_summary
from .checks import CheckConfig, CheckError, DatabricksRunner, build as build_check, interpret as check_result
from .dbt import export as dbt_export
from .notify import EVENTS, Event, Notifier, check_webhook, field_link, public_base, settings_view
from .text import same_type
from .table_rules import (JOIN_TYPES, MAX_JOINS, for_display, join_text, load_sql, normalize_rules,
                          rule_warnings, suggested_rules)
from .security import AuthConfig, Principal, RateLimiter, SecurityMiddleware, require, role_for
from .workspace import MAX_ROWS, Project, Workspace, list_samples, read_table_file, valid_email

STATIC = Path(__file__).parent / "static"
SAMPLES = Path(__file__).resolve().parent.parent / "samples"
MAX_UPLOAD = 25 * 1024 * 1024
MAX_AI_BULK = 50


class ProjectRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=500)


XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
FORMULA_START = ("=", "+", "-", "@", "\t", "\r")
README_ROWS = [dict(step=s) for s in (
    "1. Review each row on the first sheet. The recommendation and confidence come from Schema Compass.",
    "2. Set reviewer_status from the dropdown: Mapped, No source, Needs research or Rejected. Leave To do for later.",
    "3. Mapped: leave mapped_source_table/mapped_source_column blank to accept the suggested source, or fill them in.",
    "4. Optional: mapping_type (dropdown), transformation (the load rule), additional_sources (table.column, comma-separated) and notes.",
    "5. In Schema Compass, open Decisions and drop this file on Import a reviewed spreadsheet.",
    "Rows that match the decision already recorded are skipped, so re-uploading the same file is safe.")]
MAX_BATCH = 500          # decisions per batch request
MAX_IMPORT_ROWS = 5000   # rows per imported review sheet
DECISION_WORDS = {  # what reviewers type in a status column
    "approved": "approved", "approve": "approved", "mapped": "approved", "yes": "approved", "y": "approved",
    "accept": "approved", "accepted": "approved", "ok": "approved", "confirmed": "approved",
    "rejected": "rejected", "reject": "rejected", "no": "rejected", "wrong": "rejected",
    "no source": "no_source", "no_source": "no_source", "none": "no_source", "n/a": "no_source",
    "not applicable": "no_source", "needs research": "needs_research", "needs_research": "needs_research",
    "research": "needs_research", "tbd": "needs_research", "todo": "needs_research", "to do": "",
}


class MatchRequest(BaseModel):
    table: str
    column: str | None = None
    platform: str | None = None
    k: int = Field(default=5, ge=1, le=20)
    rerank: bool = False


class FeedbackRequest(BaseModel):
    target_table: str = Field(max_length=500)
    target_column: str | None = Field(default=None, max_length=300)
    source_table: str = Field(default="", max_length=500)
    source_column: str | None = Field(default=None, max_length=300)
    decision: str
    reviewer: str = Field(default="", max_length=120)
    note: str = Field(default="", max_length=2000)
    confidence: float | None = None
    mapping_type: str = Field(default="", max_length=40)
    transformation: str = Field(default="", max_length=4000)
    extra_sources: list[str] = Field(default_factory=list, max_length=MAX_EXTRA_SOURCES)


def invalid_fields(error: ValidationError, model: type[BaseModel]) -> str:
    """Name the fields that failed validation, using the model's own field names, never the error's text."""
    failed = {problem["loc"][0] for problem in error.errors() if problem.get("loc")}
    names = [name for name in model.model_fields if name in failed]
    if not names:
        return "This row has a value that can't be read."
    return f"Check {', '.join(names)}: a value is missing, too long or not allowed."


class NotifyRequest(BaseModel):
    webhook: str | None = Field(default=None, max_length=600)  # None keeps the saved URL, "" removes it
    events: list[str] = Field(default_factory=lambda: list(EVENTS), max_length=10)
    email: bool = True


class UnityImportRequest(BaseModel):
    catalog: str = Field(default="", max_length=255)  # empty with refresh
    schemas: list[str] = Field(default_factory=list, max_length=unity.MAX_SCHEMAS)
    keep_others: bool = False
    refresh: bool = False     # read again the schemas imported before
    confirm: bool = False     # go ahead even though tables would be removed


class CommentRequest(BaseModel):
    target_table: str = Field(max_length=500)
    target_column: str | None = Field(default=None, max_length=300)
    body: str = Field(min_length=1, max_length=MAX_COMMENT)
    author: str = Field(default="", max_length=120)


class AssignRequest(BaseModel):
    target_table: str = Field(max_length=500)
    target_column: str | None = Field(default=None, max_length=300)
    assignee: str = Field(default="", max_length=MAX_ASSIGNEE)
    by: str = Field(default="", max_length=120)


class JoinRule(BaseModel):
    table: str = Field(default="", max_length=500)
    alias: str = Field(default="", max_length=64)
    type: str = Field(default="left", max_length=10)
    on: str = Field(default="", max_length=1000)


class TableRulesRequest(BaseModel):
    target_table: str = Field(max_length=500)
    driving_table: str = Field(default="", max_length=500)
    driving_alias: str = Field(default="", max_length=64)
    joins: list[JoinRule] = Field(default_factory=list, max_length=MAX_JOINS)
    filters: str = Field(default="", max_length=2000)
    key_columns: list[str] = Field(default_factory=list, max_length=50)
    dedup_order: str = Field(default="", max_length=500)
    grain: str = Field(default="", max_length=300)
    notes: str = Field(default="", max_length=2000)
    author: str = Field(default="", max_length=120)


class ValueEntry(BaseModel):
    source: str = Field(default="", max_length=200)
    target: str = Field(default="", max_length=200)


class ValueMapRequest(BaseModel):
    target_table: str = Field(max_length=500)
    target_column: str = Field(min_length=1, max_length=300)
    entries: list[ValueEntry] = Field(default_factory=list, max_length=MAX_ENTRIES)
    default_kind: str = Field(default="null", max_length=10)
    default_value: str = Field(default="", max_length=200)
    author: str = Field(default="", max_length=120)


# No source_table column: an S2T workbook reloaded as a reference reads every tab, and these aren't mappings.
class CheckRequest(BaseModel):
    target_table: str = Field(max_length=500)


class QualityRequest(BaseModel):
    target_table: str = Field(max_length=500)
    target_column: str = Field(min_length=1, max_length=300)
    required: bool = False
    unique: bool = False
    allowed: list[str] = Field(default_factory=list, max_length=MAX_ALLOWED)
    pattern: str = Field(default="", max_length=300)
    min: str = Field(default="", max_length=200)
    max: str = Field(default="", max_length=200)
    max_length: int | None = None
    note: str = Field(default="", max_length=500)
    author: str = Field(default="", max_length=120)


QUALITY_COLUMNS = ["target_table", "target_column", "data_type", "required", "unique", "allowed_values", "pattern",
                   "minimum", "maximum", "max_length", "note", "set_by", "set_at"]
VALUE_MAP_COLUMNS = ["target_table", "target_column", "reads_from", "source_value", "target_value", "other_values"]


class SignOffRequest(BaseModel):
    target_table: str = Field(max_length=500)
    note: str = Field(default="", max_length=MAX_NOTE)
    by: str = Field(default="", max_length=120)


RULE_COLUMNS = ["target_table", "driving_table", "joins", "filters", "key_columns", "keep_on_duplicates", "grain",
                "notes", "saved_by", "saved_at"]
USAGE_COLUMNS = ["source_table", "source_column", "source_datatype", "target_table", "target_column", "status",
                 "role", "mapping_type", "transformation"]


class FeedbackBatch(BaseModel):
    decisions: list[FeedbackRequest] = Field(max_length=MAX_BATCH)


class MemberRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    role: str | None = None  # viewer | reviewer | owner; null removes the member


class VisibilityRequest(BaseModel):
    visibility: str


def index_page() -> str:
    """The page, with each script and stylesheet link tagged by a hash of the file, so browsers fetch the new
    files after an upgrade instead of reusing cached ones from the last version."""
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    for name in ("app.css", "app.js"):
        digest = hashlib.sha256((STATIC / name).read_bytes()).hexdigest()[:12]
        html = html.replace(f'"/static/{name}"', f'"/static/{name}?v={digest}"')
    return html


async def read_upload(file: UploadFile, limit: int = MAX_UPLOAD) -> bytes:
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, f"File is larger than {limit // (1024 * 1024)} MB.")
    if not data:
        raise HTTPException(400, "The file is empty.")
    return data


def create_app(workspace: Workspace, *, embedder=None, reranker=None, samples_dir: Path = SAMPLES,
               auth: AuthConfig | None = None, limiter: RateLimiter | None = None,
               notifier: Notifier | None = None, checks: CheckConfig | None = None,
               check_runner=None) -> FastAPI:
    app = FastAPI(title="Schema Compass", version=__version__)
    auth = auth or AuthConfig.from_env()
    limiter = limiter or RateLimiter()
    notifier = notifier or Notifier.from_env()
    checks = checks or CheckConfig.from_env()
    check_runner = check_runner or (DatabricksRunner(checks) if checks.enabled else None)
    app.add_middleware(SecurityMiddleware)
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    def who(request: Request) -> Principal:
        return auth.principal(request)

    def project(pid: str) -> Project:
        try:
            return workspace.get(pid)
        except KeyError:
            raise HTTPException(404, "Project not found.")

    def access(request: Request, pid: str, needed: str = "viewer") -> tuple[Principal, Project, str]:
        user = who(request)
        p = project(pid)
        return user, p, require(user, p.meta, needed)

    def limit(user: Principal, action: str):
        limiter.check(user.email, action)

    def summary(p: Project, user: Principal) -> dict:
        info = p.summary()
        info.pop("notify", None)  # the webhook URL lets anyone post to the channel
        info["my_role"] = role_for(user, p.meta)
        if info["my_role"] != "owner":
            info.pop("members", None)
        return info

    def engine(p: Project):
        try:
            return p.engine(embedder=embedder, reranker=reranker)
        except ValueError as error:
            raise HTTPException(409, str(error))

    def resolve(e, table: str, column: str | None, platform: str | None = None):
        try:
            target = e.target.find_table(table, platform or None)
        except ValueError as error:
            raise HTTPException(404, str(error))
        field = None
        if column and column.strip():
            field = target.column(column)
            if field is None:
                raise HTTPException(404, f"Column '{column}' is not in {target.name}.")
        return target, field

    def source_ref(e, table: str, column: str | None) -> tuple:
        """Resolve a source table (id or name) and optional column, or raise a 400 naming the problem."""
        try:
            source = e.source.find_table(table)
        except ValueError as error:
            raise HTTPException(400, f"Source: {error}")
        field = None
        if column and column.strip():
            field = source.column(column)
            if field is None:
                raise HTTPException(400, f"Source column '{column}' is not in {source.name}.")
        return source, field

    def checked_decision(e, body: FeedbackRequest, user: Principal) -> dict:
        """Validate a decision against the project's metadata and store tables by id, columns by name."""
        data = body.model_dump()
        try:
            target, field = resolve(e, body.target_table, body.target_column)
        except HTTPException as error:
            raise HTTPException(400, f"Target: {error.detail}")
        data.update(target_table=target.id, target_column=field.name if field else None,
                    target_datatype=(field.data_type or "") if field else "")
        if body.source_table.strip():
            source, column = source_ref(e, body.source_table, body.source_column)
            if field is not None and column is None:
                raise HTTPException(400, "Choose a source column for a target column.")
            data.update(source_table=source.id, source_column=column.name if column else None,
                        source_datatype=(column.data_type or "") if column else "")
        else:
            data.update(source_table="", source_column=None)
        extras = []
        for ref in body.extra_sources:
            ref = ref.strip()
            if not ref:
                continue
            table, _, column = ref.rpartition(".")
            if not table:
                raise HTTPException(400, f"Additional source '{ref}' should be table.column.")
            source, col = source_ref(e, table, column)
            extras.append(f"{source.name}.{col.name}")
        data["extra_sources"] = extras
        if not user.is_local:  # behind sign-in, decisions are always recorded under the signed-in user
            data["reviewer"] = user.email
        return data

    def save_decision(e, p: Project, data: dict) -> int:
        try:
            review_id = e.feedback.record(**data)
        except ValueError as error:
            raise HTTPException(400, str(error))
        p.audit(data["reviewer"], "decision_recorded", decision=data["decision"],
                target=f"{data['target_table']}.{data['target_column'] or ''}".rstrip("."),
                source=f"{data['source_table']}.{data['source_column'] or ''}".rstrip(".") or "(none)")
        return review_id

    def recorded_for(e, target, field) -> dict | None:
        recorded = e.feedback.field_statuses().get((target.id, field.name if field else ""))
        if recorded:
            recorded = dict(recorded, problems=decision_problems(e, recorded),
                            value_map=map_summary(e.feedback.value_maps().get((target.id, recorded["target_column"]))),
                            quality=quality_summary(e.feedback.quality_rules().get((target.id, recorded["target_column"]))))
        return recorded

    def decision_problems(e, row: dict) -> list[str]:
        """What no longer matches the current metadata for one recorded decision."""
        problems = []
        try:
            target = e.target.find_table(row["target_table"])
        except ValueError:
            return [f"The target table {row['target_table'].split(':', 1)[-1]} is no longer in the target metadata."]
        tcol = target.column(row["target_column"]) if row["target_column"] else None
        if row["target_column"] and tcol is None:
            return [f"The target column {row['target_column']} is no longer in {target.name}."]
        if tcol is not None and row.get("target_datatype") and not same_type(tcol.data_type, row["target_datatype"]):
            problems.append(f"The target type changed from {row['target_datatype']} to {tcol.data_type or 'none'}.")
        if row["source_table"]:
            try:
                source = e.source.find_table(row["source_table"])
            except ValueError:
                return problems + [f"The source table {row['source_table'].split(':', 1)[-1]} is no longer in the "
                                   "source metadata."]
            scol = source.column(row["source_column"]) if row["source_column"] else None
            if row["source_column"] and scol is None:
                problems.append(f"The source column {row['source_column']} is no longer in {source.name}.")
            elif scol is not None and row.get("source_datatype") and not same_type(scol.data_type, row["source_datatype"]):
                problems.append(f"The source type changed from {row['source_datatype']} to {scol.data_type or 'none'}.")
        for ref in filter(None, (row.get("extra_sources") or "").split("|")):
            table, _, column = ref.rpartition(".")
            try:
                if e.source.find_table(table).column(column) is None:
                    raise ValueError
            except ValueError:
                problems.append(f"The additional source {ref} is no longer in the source metadata.")
        return problems

    def stale_decisions(e) -> list[dict]:
        out = []
        for row in e.feedback.field_statuses().values():
            problems = decision_problems(e, row)
            if problems:
                out.append(dict(target_table=row["target_table"].split(":", 1)[-1], target_column=row["target_column"],
                                status=row["status"],
                                source=(f"{row['source_table'].split(':', 1)[-1]}.{row['source_column']}".rstrip(".")
                                        if row["source_table"] else ""),
                                reviewer=row["reviewer"], decided_at=row["created_at"], problems=problems))
        return sorted(out, key=lambda r: (r["target_table"], r["target_column"]))

    def target_ref(e, table: str, column: str | None):
        try:
            return resolve(e, table, column)
        except HTTPException as error:
            raise HTTPException(400 if error.status_code == 404 else error.status_code, f"Target: {error.detail}")

    def actor(user: Principal, given: str) -> str:
        """Who is acting: the signed-in user, or the name typed in single-user mode."""
        name = user.email if not user.is_local else (given or "").strip()
        if not name:
            raise HTTPException(400, "Enter your name.")
        return name

    def notify(p: Project, request: Request, kind: str, title: str, *, body: str = "", table: str | None = None,
               column: str | None = None, view: str = "find", recipients: list[str] | None = None) -> None:
        """Tell the project's channel and the people involved. Never raises: delivery happens in the background."""
        settings = p.meta.get("notify") or {}
        if not settings.get("webhook") and not (notifier.email_available and recipients):
            return
        base = public_base(request)
        link = field_link(base, p.id, table, column) if table else (
            f"{base}/#{view}?project={p.id}" if base else None)
        event = Event(kind, p.meta.get("name") or p.id, title, body, link, recipients or [])
        notifier.send(settings, event, lambda action, **details: p.audit("schema-compass", action, **details))

    def discussion_for(e, target, field) -> dict:
        key = (target.id, field.name if field else "")
        return dict(assignee=e.feedback.assignments().get(key), comments=e.feedback.comments(*key))

    def with_profile(profiles: dict, table, column_name: str | None):
        return profiles.get(profile_key(table, column_name)) if column_name else None

    def usage_index(e) -> dict[tuple[str, str], list[dict]]:
        """Which target fields each source column (or table, column "") feeds: mapped fields, and fields
        still being researched with that source in mind."""
        uses: dict[tuple[str, str], list[dict]] = {}
        for (tt, tc), row in e.feedback.field_statuses().items():
            if row["status"] not in ("mapped", "needs_research"):
                continue
            base = dict(target_table=display_table(tt), target_column=tc, status=row["status"],
                        mapping_type=row["mapping_type"], transformation=row["transformation"])
            if row["source_table"]:
                uses.setdefault((row["source_table"], row["source_column"].casefold()), []).append(
                    dict(base, role="primary"))
            for ref in filter(None, (row.get("extra_sources") or "").split("|")):
                table, _, column = ref.rpartition(".")
                try:
                    source = e.source.find_table(table)
                except ValueError:
                    continue
                uses.setdefault((source.id, column.casefold()), []).append(dict(base, role="additional"))
        for found in uses.values():
            found.sort(key=lambda u: (u["target_table"], u["target_column"]))
        return uses

    def rules_for(e, target) -> dict:
        """A target table's saved rules (or a suggested start), with what the draft SQL can't do yet."""
        statuses, saved = e.feedback.field_statuses(), e.feedback.table_rules().get(target.id)
        rules = saved["rules"] if saved else None
        return dict(table=target.to_dict(), rules=for_display(rules),
                    saved_by=saved["author"] if saved else "", saved_at=saved["created_at"] if saved else "",
                    versions=saved["versions"] if saved else 0,
                    suggested=None if saved else for_display(suggested_rules(statuses, target, e.source)),
                    warnings=rule_warnings(rules, statuses, target, e.source), join_types=list(JOIN_TYPES))

    def current_snapshot(e, target, statuses=None, rules=None) -> dict:
        statuses = statuses if statuses is not None else e.feedback.field_statuses()
        rules = rules if rules is not None else e.feedback.table_rules()
        return snapshot(target, statuses, (rules.get(target.id) or {}).get("rules"), e.feedback.value_maps(),
                        e.feedback.quality_rules())

    def signoff_state(e, target, latest=None, current=None) -> dict:
        """The latest signed-off version of a table, and whether the mapping still matches it."""
        latest = latest if latest is not None else e.feedback.signoff(target.id)
        if not latest:
            return dict(version=0, changed=False, changes=[])
        diff = compare(latest["snapshot"], current or current_snapshot(e, target))
        changes = [describe(c) for c in diff["fields"]] + (["The table rules changed."] if diff["rules_changed"] else [])
        return dict(version=latest["version"], signed_by=latest["signed_by"], signed_at=latest["created_at"],
                    note=latest["note"], changed=diff["changed"], changes=changes,
                    changed_fields=[c["column"] for c in diff["fields"] if c["change"] != "removed"], rules_changed=diff["rules_changed"])

    def readiness(e, target) -> dict:
        """What stops a table from being signed off: fields still open, and decisions the metadata no longer supports."""
        statuses = e.feedback.field_statuses()
        open_fields, stale = [], []
        for c in target.columns:
            row = statuses.get((target.id, c.name))
            if not row or row["status"] not in ("mapped", "no_source"):
                open_fields.append(c.name)
            elif decision_problems(e, row):
                stale.append(c.name)
        return dict(open=open_fields, stale=stale, ready=bool(target.columns) and not open_fields and not stale)

    def signoff_view(e, target, role: str) -> dict:
        return dict(table=target.to_dict(), versions=e.feedback.signoffs(target.id), state=signoff_state(e, target),
                    readiness=readiness(e, target), can_sign=role == "owner")

    def value_map_view(e, p, target, field) -> dict:
        """A field's value mapping, the source column it reads, and example source values not yet listed."""
        row = e.feedback.field_statuses().get((target.id, field.name)) or {}
        current = e.feedback.value_maps().get((target.id, field.name))
        source, suggested = None, []
        if row.get("status") == "mapped" and row.get("source_table"):
            try:
                table = e.source.find_table(row["source_table"])
                col = table.column(row["source_column"])
            except ValueError:
                col = None
            if col is not None:
                source = dict(table=table.name, column=col.name, data_type=col.data_type or "")
                listed = {x["source"] for x in (current or {}).get("entries", [])}
                profile = p.profiles("source").get(profile_key(table, col.name)) or {}
                suggested = [v for v in profile.get("samples", []) if v not in listed]
        return dict(field=dict(table=target.name, table_id=target.id, column=field.name, data_type=field.data_type or ""),
                    status=row.get("status", "todo"), mapping_type=row.get("mapping_type", ""), source=source,
                    value_map=current, summary=map_summary(current), suggested=suggested)

    def save_values(e, p, user, target, field, body: dict, author: str):
        try:
            value_map = normalize_values(body.get("entries") or [], body.get("default_kind", "null"),
                                         body.get("default_value", ""))
            e.feedback.save_value_map(target_table=target.id, target_column=field.name, value_map=value_map,
                                      author=author)
        except ValueError as error:
            raise HTTPException(400, str(error))
        p.audit(author, "value_map_saved", target=f"{target.id}.{field.name}", values=len(value_map["entries"]))
        return value_map_view(e, p, target, field)

    def value_map_rows(e) -> list[dict]:
        statuses, rows = e.feedback.field_statuses(), []
        for (tt, tc), vm in sorted(e.feedback.value_maps().items()):
            row = statuses.get((tt, tc)) or {}
            other = map_summary(vm).split(", ", 1)[1]
            rows += [dict(target_table=display_table(tt), target_column=tc,
                          reads_from=f"{display_table(row['source_table'])}.{row['source_column']}"
                          if row.get("source_table") else "", source_value=x["source"], target_value=x["target"], other_values=other) for x in vm["entries"]]
        return rows

    def mapped_source(e, row: dict):
        """The source table and column a mapped decision reads, or (None, None)."""
        if row.get("status") != "mapped" or not row.get("source_table"):
            return None, None
        try:
            table = e.source.find_table(row["source_table"])
            return table, table.column(row["source_column"])
        except ValueError:
            return None, None

    def quality_view(e, p, target, field) -> dict:
        """A field's data quality rules, what a profile or value mapping suggests, and what to watch for."""
        row = e.feedback.field_statuses().get((target.id, field.name)) or {}
        current = e.feedback.quality_rules().get((target.id, field.name))
        table, col = mapped_source(e, row)
        profile = p.profiles("source").get(profile_key(table, col.name)) if col is not None else None
        value_map = e.feedback.value_maps().get((target.id, field.name))
        warnings = []
        if (current or {}).get("required") and row.get("status") not in ("mapped", "no_source"):
            warnings.append("Required, but the field isn't mapped yet: until it is, every row fails this rule.")
        elif (current or {}).get("required") and row.get("status") == "no_source" and not row.get("transformation"):
            warnings.append("Required, but the decision says there's no source and no rule fills it.")
        if (current or {}).get("allowed") and value_map and value_map.get("default_kind") == "keep":
            warnings.append("The value mapping keeps unlisted source values, so they may not be in the allowed list.")
        return dict(field=dict(table=target.name, table_id=target.id, column=field.name, data_type=field.data_type or ""),
                    status=row.get("status", "todo"), rules=current, summary=quality_summary(current),
                    suggested=quality_suggestions(profile, value_map, field.data_type), warnings=warnings,
                    source=dict(table=table.name, column=col.name) if col is not None else None)

    def quality_rows(e) -> list[dict]:
        rows, catalog = [], {t.id: t for t in e.target.tables}
        for (tt, tc), r in sorted(e.feedback.quality_rules().items()):
            column = catalog[tt].column(tc) if tt in catalog else None
            rows.append(dict(target_table=display_table(tt), target_column=tc,
                             data_type=(column.data_type if column is not None else "") or "",
                             required="yes" if r.get("required") else "", unique="yes" if r.get("unique") else "",
                             allowed_values=", ".join(r.get("allowed") or []), pattern=r.get("pattern", ""),
                             minimum=r.get("min", ""), maximum=r.get("max", ""), max_length=r.get("max_length") or "",
                             note=r.get("note", ""), set_by=r["author"], set_at=r["created_at"]))
        return rows

    def need_ai(rerank: bool, user: Principal | None = None, role: str | None = None):
        if not rerank:
            return
        if reranker is None:
            raise HTTPException(400, "AI review is not configured on this server.")
        if role is not None and role == "viewer":
            raise HTTPException(403, "AI review needs the reviewer role on the project.")
        if user is not None:
            limit(user, "ai")

    # ------------------------------------------------------------------ meta
    page = index_page()

    @app.get("/")
    def index():
        return HTMLResponse(page, headers={"Cache-Control": "no-cache"})

    @app.get("/healthz")
    def health():
        return dict(status="ok", version=__version__)

    @app.get("/api/config")
    def config(request: Request):
        user = who(request)
        return dict(version=__version__, user=None if user.is_local else user.email, auth=auth.mode,
                    is_admin=user.is_admin, can_create=auth.can_create(user),
                    ai_review=getattr(reranker, "model", None),
                    embeddings=getattr(embedder, "model_name", None), max_ai_bulk=MAX_AI_BULK,
                    data_checks=checks.enabled, unity_import=checks.enabled)

    # --------------------------------------------------------------- samples
    def sample_dir(sample_id: str) -> Path:
        match = next((m for m in list_samples(samples_dir) if m["id"] == sample_id), None)
        if match is None:
            raise HTTPException(404, "Sample not found.")
        return samples_dir / match["id"]

    @app.get("/api/samples")
    def samples(request: Request):
        who(request)
        return [{k: m.get(k) for k in ("id", "name", "tagline", "scenario", "source", "target", "features",
                                        "examples")} for m in list_samples(samples_dir)]

    def owner_for_new(user: Principal) -> str | None:
        if not auth.can_create(user):
            raise HTTPException(403, "Only administrators can create projects on this server.")
        limit(user, "write")
        return None if user.is_local else user.email

    @app.post("/api/samples/{sample_id}/projects")
    def create_sample_project(sample_id: str, request: Request):
        user = who(request)
        p = workspace.create_from_sample(sample_dir(sample_id), owner=owner_for_new(user))
        p.audit(user.email, "project_created", sample=sample_id)
        return summary(p, user)

    @app.get("/api/samples/{sample_id}.zip")
    def sample_zip(sample_id: str, request: Request):
        who(request)
        folder = sample_dir(sample_id)
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(folder.rglob("*")):
                if path.is_file() and path.name != ".DS_Store":
                    archive.write(path, f"{folder.name}/{path.relative_to(folder).as_posix()}")
        return Response(buffer.getvalue(), media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="schema-compass-sample-{folder.name}.zip"'})

    # -------------------------------------------------------------- projects
    @app.get("/api/projects")
    def list_projects(request: Request):
        user = who(request)
        return [summary(p, user) for p in workspace.projects() if role_for(user, p.meta)]

    @app.post("/api/projects")
    def create_project(body: ProjectRequest, request: Request):
        user = who(request)
        try:
            p = workspace.create(body.name, body.description, owner=owner_for_new(user))
        except ValueError as error:
            raise HTTPException(400, str(error))
        p.audit(user.email, "project_created")
        return summary(p, user)

    @app.delete("/api/projects/{pid}")
    def delete_project(pid: str, request: Request):
        user, p, _ = access(request, pid, "owner")
        p.audit(user.email, "project_deleted")
        workspace.delete(pid, by=None if user.is_local else user.email)
        return dict(deleted=pid)

    @app.get("/api/deleted-projects")
    def deleted_projects(request: Request):
        """Deleted projects the person owns, which they can bring back."""
        user = who(request)
        return [dict(id=p.id, name=p.meta["name"], deleted_at=p.meta["deleted_at"], deleted_by=p.meta.get("deleted_by"))
                for p in workspace.deleted() if role_for(user, p.meta) == "owner"]

    @app.post("/api/deleted-projects/{pid}/restore")
    def undelete_project(pid: str, request: Request):
        user = who(request)
        p = next((p for p in workspace.deleted() if p.id == pid), None)
        if p is None:
            raise HTTPException(404, "Project not found.")
        require(user, p.meta, "owner")
        limit(user, "write")
        p = workspace.undelete(pid)
        p.audit(user.email, "project_undeleted")
        return summary(p, user)

    @app.get("/api/projects/{pid}/backup.zip")
    def download_backup(pid: str, request: Request):
        """Everything in the project as one file. Owners only: it includes the activity log."""
        user, p, _ = access(request, pid, "owner")
        limit(user, "bulk")
        try:
            data = backup.create(p)
        except ValueError as error:
            raise HTTPException(413, str(error))
        p.audit(user.email, "backup_downloaded")
        name = re.sub(r"[^a-z0-9]+", "-", p.meta["name"].lower()).strip("-")[:40] or "project"
        return Response(data, media_type="application/zip", headers={"Content-Disposition":
                        f'attachment; filename="{name}-backup-{datetime.now(timezone.utc):%Y-%m-%d}.zip"'})

    @app.post("/api/backups/restore")
    async def restore_backup(request: Request, file: UploadFile = File(...)):
        """Create a new project from a backup. The person restoring it becomes its owner."""
        user = who(request)
        owner = owner_for_new(user)
        limit(user, "bulk")
        data = await read_upload(file, backup.MAX_BACKUP)
        try:
            p = await run_in_threadpool(backup.restore, workspace, data, owner=owner, by=user.email)
        except ValueError as error:
            raise HTTPException(400, str(error))
        p.audit(user.email, "project_restored_from_backup", backup_made_at=p.meta["restored"]["backup_made_at"])
        return summary(p, user)

    @app.get("/api/projects/{pid}")
    def get_project(pid: str, request: Request):
        user, p, _ = access(request, pid)
        info = summary(p, user)
        if info["ready"]:
            e = engine(p)
            kinds: dict[str, int] = {}
            for chunk in e.knowledge.chunks:
                kinds[chunk.kind] = kinds.get(chunk.kind, 0) + 1
            decisions = e.feedback.latest() if e.feedback else []
            info["stats"] = dict(
                source_tables=len(e.source), source_columns=len(e.source.columns),
                target_tables=len(e.target), target_columns=len(e.target.columns),
                knowledge=kinds, s2t_rows=len(e.knowledge.mappings),
                approved=sum(d["decision"] == "approved" for d in decisions),
                rejected=sum(d["decision"] == "rejected" for d in decisions))
        return info

    @app.post("/api/projects/{pid}/members")
    def set_member(pid: str, body: MemberRequest, request: Request):
        user, p, _ = access(request, pid, "owner")
        if user.is_local:
            raise HTTPException(400, "Sharing needs sign-in. Run the server behind an identity proxy "
                                     "(SCHEMA_COMPASS_AUTH=proxy) to add members.")
        limit(user, "write")
        if not p.meta.get("members"):  # first member on a shared legacy project: keep the caller as owner
            p.meta["members"] = {user.email: "owner"}
        try:
            p.set_member(body.email, body.role)
        except ValueError as error:
            raise HTTPException(400, str(error))
        p.audit(user.email, "member_changed", member=body.email, role=body.role or "removed")
        return summary(p, user)

    @app.post("/api/projects/{pid}/visibility")
    def set_visibility(pid: str, body: VisibilityRequest, request: Request):
        user, p, _ = access(request, pid, "owner")
        try:
            p.set_visibility(body.visibility)
        except ValueError as error:
            raise HTTPException(400, str(error))
        p.audit(user.email, "visibility_changed", visibility=body.visibility)
        return summary(p, user)

    def notify_view(p: Project) -> dict:
        recent = [a for a in p.audit_log(500) if a["action"] in ("notification_sent", "notification_failed")][-5:]
        return dict(settings_view(p.meta), email_available=notifier.email_available,
                    event_names=EVENTS, recent=recent[::-1])

    @app.get("/api/projects/{pid}/notifications")
    def get_notifications(pid: str, request: Request):
        """Where this project's notifications go. Owners only: the webhook lets anyone post to the channel."""
        _, p, _ = access(request, pid, "owner")
        return notify_view(p)

    @app.put("/api/projects/{pid}/notifications")
    def put_notifications(pid: str, body: NotifyRequest, request: Request):
        user, p, _ = access(request, pid, "owner")
        limit(user, "write")
        unknown = [e for e in body.events if e not in EVENTS]
        if unknown:
            raise HTTPException(400, f"Unknown event: {', '.join(unknown)}.")
        saved = dict(p.meta.get("notify") or {})
        if body.webhook is not None:
            try:
                saved["webhook"] = check_webhook(body.webhook, notifier.hosts) if body.webhook.strip() else ""
            except ValueError as error:
                raise HTTPException(400, str(error))
        saved.update(events=[e for e in EVENTS if e in body.events], email=body.email)
        p.meta["notify"] = saved
        p.save_meta()
        p.audit(user.email, "notifications_changed", webhook=settings_view(p.meta)["webhook_host"] or "(none)",
                events=",".join(saved["events"]), email=body.email)
        return notify_view(p)

    @app.post("/api/projects/{pid}/notifications/test")
    def test_notification(pid: str, request: Request):
        user, p, _ = access(request, pid, "owner")
        limit(user, "write")
        base = public_base(request)
        try:
            notifier.test(p.meta.get("notify") or {}, p.meta.get("name") or p.id,
                          f"{base}/#find?project={p.id}" if base else None)
        except (ValueError, RuntimeError) as error:
            raise HTTPException(400, f"The test message wasn't delivered: {error}.")
        p.audit(user.email, "notification_test_sent")
        return dict(ok=True)

    @app.get("/api/projects/{pid}/audit")
    def audit_log(pid: str, request: Request, limit_rows: int = 500):
        _, p, _ = access(request, pid, "owner")
        return p.audit_log(min(limit_rows, 2000))

    @app.post("/api/projects/{pid}/metadata/{side}")
    async def upload_metadata(pid: str, side: str, request: Request, file: UploadFile = File(...),
                              platform: str = Form("SNOWFLAKE")):
        if side not in {"source", "target"}:
            raise HTTPException(404, "Unknown side.")
        user, p, _ = access(request, pid, "owner")
        limit(user, "upload")
        try:
            report = p.import_metadata(side, file.filename or "metadata.csv", await read_upload(file),
                                       platform.upper())
        except (ValueError, KeyError) as error:
            raise HTTPException(400, str(error))
        p.audit(user.email, "metadata_uploaded", side=side, file=report.get("file"),
                tables=report.get("tables"), columns=report.get("columns"))
        return after_metadata(p, request, user, side, report)

    def after_metadata(p: Project, request: Request, user: Principal, side: str, report: dict) -> dict:
        try:  # decisions that the new metadata no longer supports
            report = dict(report, stale_decisions=len(stale_decisions(p.engine(embedder=embedder, reranker=reranker))))
        except ValueError:  # the other side isn't uploaded yet
            pass
        if report.get("stale_decisions"):
            n = report["stale_decisions"]
            notify(p, request, "recheck", f"{user.email if not user.is_local else 'Someone'} uploaded new {side} "
                   f"metadata: {n} decision{'s' if n != 1 else ''} to recheck", view="reviews")
        return report

    # --------------------------------------------------------------- Unity Catalog
    def warehouse_token(request: Request, user: Principal, what: str) -> str | None:
        """The signed-in person's Databricks token, or None to use the server's own access."""
        if checks.auth != "user" or user.is_local:
            return None
        token = request.headers.get("x-forwarded-access-token")
        if not token:
            raise HTTPException(409, f"{what} with your own Databricks access, but the app didn't receive "
                                     "your sign-in. An administrator turns on user authorization with the sql "
                                     "scope for this app, or sets SCHEMA_COMPASS_CHECK_AUTH=app.")
        return token

    def unity_call(pid: str, request: Request, action: str):
        """Checks every Unity Catalog request: a project owner, on a server with a warehouse."""
        user, p, _ = access(request, pid, "owner")
        if not checks.enabled or check_runner is None:
            raise HTTPException(409, "Importing from Unity Catalog is off on this server. An administrator turns it on "
                                     "by naming a Databricks SQL warehouse in SCHEMA_COMPASS_CHECK_WAREHOUSE.")
        limit(user, action)
        return user, p, warehouse_token(request, user, "Imports run")

    @app.get("/api/projects/{pid}/unity/catalogs")
    def unity_catalogs(pid: str, request: Request):
        _, _, token = unity_call(pid, request, "browse")
        try:
            return dict(catalogs=unity.list_catalogs(check_runner, token))
        except CheckError as error:
            raise HTTPException(502, str(error))

    @app.get("/api/projects/{pid}/unity/schemas")
    def unity_schemas(pid: str, catalog: str, request: Request):
        _, _, token = unity_call(pid, request, "browse")
        try:
            return dict(catalog=catalog, schemas=unity.list_schemas(check_runner, token, catalog))
        except ValueError as error:
            raise HTTPException(400, str(error))
        except CheckError as error:
            raise HTTPException(502, str(error))

    @app.post("/api/projects/{pid}/unity/{side}")
    def unity_import(pid: str, side: str, body: UnityImportRequest, request: Request):
        """Import schemas from Unity Catalog, or refresh the ones imported before. If tables would disappear from
        the project, nothing is saved until the request is sent again with confirm."""
        if side not in {"source", "target"}:
            raise HTTPException(404, "Unknown side.")
        user, p, token = unity_call(pid, request, "upload")
        saved = p.meta.get(f"{side}_unity") or {}
        if body.refresh:
            if not saved:
                raise HTTPException(409, f"The {side} metadata wasn't imported from Unity Catalog, so there's nothing to refresh.")
            chosen = keep = saved
        else:
            if not body.catalog or not body.schemas:
                raise HTTPException(400, "Choose a catalog and at least one schema.")
            chosen = {body.catalog: sorted(set(body.schemas))}
            keep = dict(saved, **{body.catalog: sorted({*saved.get(body.catalog, []), *body.schemas})}) if body.keep_others else chosen
            if len(keep) > unity.MAX_CATALOGS:
                raise HTTPException(400, f"A project can import from up to {unity.MAX_CATALOGS} catalogs.")
        by = user.email if not user.is_local else "local user"
        try:
            found, skipped = unity.fetch(check_runner, token, chosen, MAX_ROWS)
            current = p.metadata_rows(side)
            rows = unity.merge(found, current, chosen, body.keep_others or body.refresh)
            diff = unity.changes(current, rows)
            if diff["removed_tables"] and not body.confirm:
                return dict(needs_confirmation=True, changes=dict(diff, removed=len(diff["removed_tables"]),
                                                                  removed_tables=diff["removed_tables"][:10]))
            report = p.import_unity(side, rows, unity.label(keep), keep)
        except ValueError as error:
            raise HTTPException(400, str(error))
        except CheckError as error:
            p.audit(by, "unity_import_failed", side=side, error=str(error)[:300])
            raise HTTPException(502, str(error))
        p.audit(by, "metadata_refreshed" if body.refresh else "metadata_imported", side=side, file=report["file"],
                tables=report["tables"], columns=report["columns"])
        diff = dict(diff, removed=len(diff["removed_tables"]), removed_tables=diff["removed_tables"][:10])
        return after_metadata(p, request, user, side, dict(report, changes=diff, skipped=len(skipped),
                                                                   skipped_tables=skipped[:10]))

    @app.get("/api/projects/{pid}/stale")
    def stale(pid: str, request: Request):
        """Recorded decisions whose fields were removed or whose data types changed since they were made."""
        _, p, _ = access(request, pid)
        return stale_decisions(engine(p))

    # ------------------------------------------------------------- knowledge
    @app.get("/api/projects/{pid}/knowledge")
    def knowledge(pid: str, request: Request, q: str = "", k: int = 8):
        _, p, _ = access(request, pid)
        e = engine(p)
        if q.strip():
            return [dict(c.to_dict(), score=round(s, 3)) for c, s in e.knowledge.search(q, k=k)]
        return [c.to_dict() for c in e.knowledge.chunks[:200]]

    @app.post("/api/projects/{pid}/knowledge")
    async def upload_knowledge(pid: str, request: Request, file: UploadFile = File(...)):
        user, p, _ = access(request, pid, "reviewer")
        limit(user, "upload")
        try:
            result = p.add_knowledge(file.filename or "notes.txt", await read_upload(file))
        except ValueError as error:
            raise HTTPException(400, str(error))
        p.audit(user.email, "document_added", file=result["file"])
        return result

    @app.delete("/api/projects/{pid}/knowledge/{name}")
    def delete_knowledge(pid: str, name: str, request: Request):
        user, p, _ = access(request, pid, "owner")
        try:
            p.remove_knowledge(name)
        except ValueError as error:
            raise HTTPException(404, str(error))
        p.audit(user.email, "document_removed", file=name)
        return dict(deleted=name)

    # -------------------------------------------------------------- matching
    @app.get("/api/projects/{pid}/suggest")
    def suggest(pid: str, request: Request, q: str = "", table: str = "", limit: int = 12, side: str = "target"):
        """Typeahead: tables, or columns of a chosen table, on the target side or the source side."""
        _, p, _ = access(request, pid)
        e = engine(p)
        catalog = e.source if side == "source" else e.target
        limit = max(1, min(limit, 50))
        term = q.strip().casefold()
        if table.strip():
            try:
                t = catalog.find_table(table)
            except ValueError:
                return []
            return [dict(kind="column", value=c.name, label=c.logical_name or "", detail=c.data_type or "")
                    for c in t.columns if not term or term in c.name.casefold()
                    or term in (c.logical_name or "").casefold()][:limit]
        hits = [t for t in catalog.tables if not term or term in t.name.casefold()
                or term in (t.logical_name or "").casefold()]
        hits.sort(key=lambda t: (not t.short_name.casefold().startswith(term), t.name))
        return [dict(kind="table", value=t.name, label=t.logical_name or "", detail=t.platform.title(),
                     columns=len(t.columns)) for t in hits[:limit]]

    @app.get("/api/projects/{pid}/table")
    def table(pid: str, name: str, request: Request, side: str = "target"):
        _, p, _ = access(request, pid)
        e = engine(p)
        catalog = e.target if side == "target" else e.source
        try:
            return catalog.find_table(name).to_dict(columns=True)
        except ValueError as error:
            raise HTTPException(404, str(error))

    @app.post("/api/projects/{pid}/match")
    def match(pid: str, body: MatchRequest, request: Request):
        user, p, role = access(request, pid)
        need_ai(body.rerank, user, role)
        e = engine(p)
        target, field = resolve(e, body.table, body.column, body.platform)
        if field is None:
            result = e.match_table(target, k=body.k, rerank=body.rerank)
        else:
            result = e.match_column(target, field, k=body.k, rerank=body.rerank)
        result["recorded"] = recorded_for(e, target, field)
        result["discussion"] = discussion_for(e, target, field)
        if field is not None:
            result["target"]["profile"] = with_profile(p.profiles("target"), target, field.name)
            sources = p.profiles("source")
            for c in result["candidates"]:
                if c.get("source_column"):
                    c["profile"] = sources.get(f"{c['source_table']['id']}|{c['source_column']['name']}")
        return result

    # ------------------------------------------------------------- discussion
    @app.get("/api/projects/{pid}/discussion")
    def discussion(pid: str, request: Request, table: str, column: str = ""):
        _, p, _ = access(request, pid)
        e = engine(p)
        return discussion_for(e, *target_ref(e, table, column or None))

    @app.post("/api/projects/{pid}/comments")
    def add_comment(pid: str, body: CommentRequest, request: Request):
        user, p, _ = access(request, pid, "reviewer")
        limit(user, "write")
        e = engine(p)
        target, field = target_ref(e, body.target_table, body.target_column)
        author = actor(user, body.author)
        try:
            e.feedback.add_comment(target_table=target.id, target_column=field.name if field else None,
                                   author=author, body=body.body)
        except ValueError as error:
            raise HTTPException(400, str(error))
        p.audit(author, "comment_added", target=f"{target.id}.{field.name if field else ''}".rstrip("."))
        view = discussion_for(e, target, field)
        where = f"{target.name}.{field.name}" if field else target.name
        people = [view["assignee"]["assignee"]] if view["assignee"] else []
        people += [c["author"] for c in view["comments"]]
        notify(p, request, "comment", f"{author} commented on {where}", body=body.body.strip(), table=target.name,
               column=field.name if field else None,
               recipients=[r for r in people if r.casefold() != author.casefold()])
        return view

    @app.post("/api/projects/{pid}/assign")
    def assign(pid: str, body: AssignRequest, request: Request):
        user, p, _ = access(request, pid, "reviewer")
        limit(user, "write")
        e = engine(p)
        target, field = target_ref(e, body.target_table, body.target_column)
        assignee = body.assignee.strip()
        if assignee and not user.is_local and not valid_email(assignee):
            raise HTTPException(400, "Assign the field to a person's email address.")
        by = actor(user, body.by)
        try:
            e.feedback.assign(target_table=target.id, target_column=field.name if field else None,
                              assignee=assignee, assigned_by=by)
        except ValueError as error:
            raise HTTPException(400, str(error))
        p.audit(by, "field_assigned", target=f"{target.id}.{field.name if field else ''}".rstrip("."),
                assignee=assignee or "(nobody)")
        if assignee:
            where = f"{target.name}.{field.name}" if field else target.name
            notify(p, request, "assigned", f"{by} assigned {where} to {assignee}", table=target.name,
                   column=field.name if field else None,
                   recipients=[assignee] if assignee.casefold() != by.casefold() else [])
        return discussion_for(e, target, field)

    @app.get("/api/projects/{pid}/assigned")
    def assigned(pid: str, request: Request, to: str = "", include_done: bool = False):
        """Assigned fields, optionally only one person's, with their status and latest comment."""
        _, p, _ = access(request, pid)
        e = engine(p)
        statuses, talk = e.feedback.field_statuses(), e.feedback.comment_summary()
        out = []
        for key, row in e.feedback.assignments().items():
            if to.strip() and row["assignee"].casefold() != to.strip().casefold():
                continue
            status = (statuses.get(key) or {}).get("status", "todo")
            if status in ("mapped", "no_source") and not include_done:
                continue
            last = talk.get(key)
            out.append(dict(target_table=display_table(key[0]), target_column=key[1], status=status,
                            assignee=row["assignee"], assigned_by=row["assigned_by"], assigned_at=row["created_at"],
                            comments=last["total"] if last else 0,
                            last_comment=dict(author=last["author"], body=last["body"][:200],
                                              at=last["created_at"]) if last else None))
        return sorted(out, key=lambda r: (r["assignee"].casefold(), r["target_table"], r["target_column"]))

    # ---------------------------------------------------------- source usage
    @app.get("/api/projects/{pid}/source-usage")
    def source_usage(pid: str, request: Request, table: str = ""):
        """Source tables with how many columns feed a target field, or one table's columns and what they feed."""
        _, p, _ = access(request, pid)
        e = engine(p)
        uses = usage_index(e)
        if table.strip():
            try:
                source = e.source.find_table(table)
            except ValueError as error:
                raise HTTPException(404, str(error))
            profiles = p.profiles("source")
            return dict(table=source.to_dict(), feeds=uses.get((source.id, ""), []),
                        columns=[dict(c.to_dict(), profile=profiles.get(profile_key(source, c.name)),
                                      feeds=uses.get((source.id, c.name.casefold()), []))
                                 for c in source.columns])
        out = []
        for t in e.source.tables:
            used = sum(1 for c in t.columns if (t.id, c.name.casefold()) in uses)
            out.append(dict(table=t.name, id=t.id, logical_name=t.logical_name, columns=len(t.columns), used=used,
                            unused=len(t.columns) - used, table_feeds=len(uses.get((t.id, ""), []))))
        return out

    @app.get("/api/projects/{pid}/source-usage.csv")
    def source_usage_csv(pid: str, request: Request):
        """Every source column with each target field it feeds (one row per use; unused columns once)."""
        _, p, _ = access(request, pid)
        e = engine(p)
        uses = usage_index(e)
        rows = []
        for column in e.source.columns:
            base = dict(source_table=column.table.name, source_column=column.name,
                        source_datatype=column.data_type or "")
            found = uses.get((column.table.id, column.name.casefold()))
            if not found:
                rows.append(dict(base, status="unused"))
            for u in found or ():
                rows.append(dict(base, **{k: u[k] for k in ("target_table", "target_column", "status", "role",
                                                            "mapping_type", "transformation")}))
        return Response(to_csv(rows, USAGE_COLUMNS), media_type="text/csv",
                        headers={"Content-Disposition": 'attachment; filename="source_usage.csv"'})

    # -------------------------------------------------------------- profiles
    @app.post("/api/projects/{pid}/profiles/{side}")
    async def upload_profiles(pid: str, side: str, request: Request, file: UploadFile = File(...)):
        if side not in {"source", "target"}:
            raise HTTPException(404, "Unknown side.")
        user, p, _ = access(request, pid, "owner")
        limit(user, "upload")
        try:
            report = p.import_profile(side, file.filename or "profiles.csv", await read_upload(file))
        except (ValueError, KeyError) as error:
            raise HTTPException(400, str(error))
        p.audit(user.email, "profiles_uploaded", side=side, file=report["file"], columns=report["columns"])
        return report

    @app.delete("/api/projects/{pid}/profiles/{side}")
    def delete_profiles(pid: str, side: str, request: Request):
        if side not in {"source", "target"}:
            raise HTTPException(404, "Unknown side.")
        user, p, _ = access(request, pid, "owner")
        try:
            p.remove_profile(side)
        except ValueError as error:
            raise HTTPException(404, str(error))
        p.audit(user.email, "profiles_removed", side=side)
        return dict(deleted=side)

    @app.get("/api/projects/{pid}/profile-sql")
    def get_profile_sql(pid: str, table: str, request: Request, side: str = "source"):
        """A query to profile one table's columns, for an owner to run and upload the result."""
        _, p, _ = access(request, pid)
        e = engine(p)
        try:
            found = (e.target if side == "target" else e.source).find_table(table)
        except ValueError as error:
            raise HTTPException(404, str(error))
        return PlainTextResponse(profile_sql(found))

    @app.get("/api/projects/{pid}/sources")
    def search_sources(pid: str, request: Request, q: str = "", limit: int = 20):
        """Search source columns by name, business name, description or table, for a manual mapping."""
        _, p, _ = access(request, pid)
        e = engine(p)
        terms = [t for t in re.split(r"[\s.]+", q.casefold().strip()) if t][:8]
        if not terms:
            return []
        hits = []
        for column in e.source.columns:
            table = column.table
            name = column.name.casefold()
            text = " ".join(filter(None, (table.name, table.logical_name or "", column.name,
                                          column.logical_name or "", column.description or ""))).casefold()
            if not all(t in text for t in terms):
                continue
            label = (column.logical_name or "").casefold()
            rank = (0 if name in {"_".join(terms), "".join(terms)} else
                    1 if all(t in name for t in terms) else
                    2 if all(t in label for t in terms) else
                    3 if all(t in f"{table.name} {name}".casefold() for t in terms) else 4)
            hits.append((rank, len(name), table.name, column))
        hits.sort(key=lambda h: h[:3])
        return [dict(kind="source", value=f"{c.table.name}.{c.name}", table_id=c.table.id, table=c.table.name,
                     column=c.name, label=c.logical_name or "", detail=c.data_type or "",
                     description=c.description or "") for *_, c in hits[:max(1, min(limit, 50))]]

    @app.get("/api/projects/{pid}/progress")
    def progress(pid: str, request: Request, table: str = ""):
        """Mapping progress: per target table, or per column of one table."""
        _, p, _ = access(request, pid)
        e = engine(p)
        statuses = e.feedback.field_statuses()
        if table.strip():
            target, _ = resolve(e, table, None)
            owners, talk, profiles = e.feedback.assignments(), e.feedback.comment_summary(), p.profiles("target")
            maps, quality = e.feedback.value_maps(), e.feedback.quality_rules()
            checked = (e.feedback.latest_check_runs().get(target.id) or {}).get("results", [])
            columns = []
            for c in target.columns:
                r = statuses.get((target.id, c.name)) or {}
                columns.append(dict(column=c.name, logical_name=c.logical_name, data_type=c.data_type,
                                    status=r.get("status", "todo"),
                                    source=(f"{r['source_table'].split(':', 1)[-1]}.{r['source_column']}"
                                            if r.get("source_table") else ""),
                                    mapping_type=r.get("mapping_type", ""), transformation=r.get("transformation", ""),
                                    extra_sources=[x for x in r.get("extra_sources", "").split("|") if x],
                                    reviewer=r.get("reviewer", ""), note=r.get("note", ""),
                                    decided_at=r.get("created_at", ""),
                                    problems=decision_problems(e, r) if r else [],
                                    assignee=(owners.get((target.id, c.name)) or {}).get("assignee", ""),
                                    comments=(talk.get((target.id, c.name)) or {}).get("total", 0),
                                    profile=profiles.get(profile_key(target, c.name)),
                                    value_map=map_summary(maps.get((target.id, c.name))),
                                    quality=quality_summary(quality.get((target.id, c.name))),
                                    checks=[dict(label=x["label"], failing=x["failing"]) for x in checked
                                            if x["column"] == c.name]))
            table_status = statuses.get((target.id, ""))
            return dict(table=target.to_dict(), table_status=table_status, columns=columns)
        tables, signed, rules = [], e.feedback.latest_signoffs(), e.feedback.table_rules()
        for t in e.target.tables:
            counts = dict(mapped=0, no_source=0, needs_research=0, todo=0)
            for c in t.columns:
                counts[(statuses.get((t.id, c.name)) or {}).get("status", "todo")] += 1
            done = counts["mapped"] + counts["no_source"]
            state = signoff_state(e, t, signed[t.id], current_snapshot(e, t, statuses, rules)) if t.id in signed \
                else dict(version=0, changed=False)
            tables.append(dict(table=t.name, id=t.id, logical_name=t.logical_name, columns=len(t.columns),
                               done=done, signoff=dict(version=state["version"], changed=state["changed"],
                                                       signed_at=state.get("signed_at", "")), **counts))
        return tables

    @app.get("/api/projects/{pid}/table-rules")
    def get_table_rules(pid: str, table: str, request: Request):
        _, p, _ = access(request, pid)
        e = engine(p)
        return rules_for(e, target_ref(e, table, None)[0])

    @app.put("/api/projects/{pid}/table-rules")
    def put_table_rules(pid: str, body: TableRulesRequest, request: Request):
        """Save how a target table's sources join, filter and dedupe. Earlier versions are kept."""
        user, p, _ = access(request, pid, "reviewer")
        limit(user, "write")
        e = engine(p)
        target, _ = target_ref(e, body.target_table, None)
        author = actor(user, body.author)
        try:
            rules = normalize_rules(body.model_dump(), e.source, target)
            e.feedback.save_table_rules(target_table=target.id, rules=rules, author=author)
        except ValueError as error:
            raise HTTPException(400, str(error))
        p.audit(author, "table_rules_saved", target=target.id, joins=len(rules["joins"]))
        return rules_for(e, target)

    @app.get("/api/projects/{pid}/load-sql")
    def get_load_sql(pid: str, table: str, request: Request, download: bool = False):
        """A draft load query for one target table, with checks, for someone to run where they have access."""
        _, p, _ = access(request, pid)
        e = engine(p)
        target, _ = resolve(e, table, None)
        saved = e.feedback.table_rules().get(target.id)
        try:
            sql = load_sql(target, saved["rules"] if saved else None, e.feedback.field_statuses(), e.source,
                           e.feedback.value_maps(), e.feedback.quality_rules())
        except ValueError as error:
            raise HTTPException(409, str(error))
        headers = {}
        if download:
            name = re.sub(r"[^A-Za-z0-9_.-]", "_", target.short_name)
            headers["Content-Disposition"] = f'attachment; filename="load_{name}.sql"'
        return PlainTextResponse(sql, headers=headers)

    @app.get("/api/projects/{pid}/dbt.zip")
    def get_dbt_zip(pid: str, request: Request, table: str | None = None):
        """A dbt project with a model per target table, its sources, and tests from the data quality rules."""
        _, p, _ = access(request, pid)
        e = engine(p)
        targets = [resolve(e, table, None)[0]] if table else list(e.target.tables)
        try:
            data, models, left_out = dbt_export(p.meta.get("name") or "project", targets, e.feedback.table_rules(),
                                                e.feedback.field_statuses(), e.source, e.feedback.value_maps(),
                                                e.feedback.quality_rules())
        except ValueError as error:
            raise HTTPException(409, str(error))
        name = re.sub(r"[^A-Za-z0-9_.-]", "_", targets[0].short_name if table else "project")
        return Response(data, media_type="application/zip", headers={
            "Content-Disposition": f'attachment; filename="dbt_{name}.zip"',
            "X-Models": str(len(models)), "X-Left-Out": str(len(left_out))})

    def value_field(e, table: str, column: str):
        target, field = target_ref(e, table, column)
        if field is None:
            raise HTTPException(400, "Choose a target column.")
        return target, field

    @app.get("/api/projects/{pid}/value-map")
    def get_value_map(pid: str, table: str, column: str, request: Request):
        _, p, _ = access(request, pid)
        e = engine(p)
        return value_map_view(e, p, *value_field(e, table, column))

    @app.put("/api/projects/{pid}/value-map")
    def put_value_map(pid: str, body: ValueMapRequest, request: Request):
        """Save how a field's source values become target values. An empty list clears it."""
        user, p, _ = access(request, pid, "reviewer")
        limit(user, "write")
        e = engine(p)
        target, field = value_field(e, body.target_table, body.target_column)
        data = body.model_dump()
        return save_values(e, p, user, target, field, data, actor(user, body.author))

    @app.post("/api/projects/{pid}/value-map/import")
    async def import_value_map(pid: str, request: Request, table: str = Form(...), column: str = Form(...),
                               author: str = Form(""), default_kind: str = Form("null"), default_value: str = Form(""),
                               file: UploadFile = File(...)):
        """Replace a field's value mapping with the source_value and target_value columns of a CSV or Excel file."""
        user, p, _ = access(request, pid, "reviewer")
        limit(user, "upload")
        e = engine(p)
        target, field = value_field(e, table, column)
        data = await read_upload(file)
        try:
            entries = value_rows_from(read_table_file(file.filename or "", data, sheet_with="source_value"))
        except ValueError as error:
            raise HTTPException(400, str(error))
        return save_values(e, p, user, target, field, dict(entries=entries, default_kind=default_kind,
                                                           default_value=default_value), actor(user, author))

    @app.get("/api/projects/{pid}/value-map.csv")
    def value_map_csv(pid: str, table: str, column: str, request: Request):
        _, p, _ = access(request, pid)
        e = engine(p)
        target, field = value_field(e, table, column)
        current = e.feedback.value_maps().get((target.id, field.name)) or dict(entries=[])
        rows = [dict(source_value=x["source"], target_value=x["target"]) for x in current["entries"]]
        name = re.sub(r"[^A-Za-z0-9_.-]", "_", f"{target.short_name}_{field.name}")
        return Response(to_csv(rows, ["source_value", "target_value"]), media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="values_{name}.csv"'})

    @app.get("/api/projects/{pid}/quality-rules")
    def get_quality(pid: str, table: str, column: str, request: Request):
        _, p, _ = access(request, pid)
        e = engine(p)
        return quality_view(e, p, *value_field(e, table, column))

    @app.put("/api/projects/{pid}/quality-rules")
    def put_quality(pid: str, body: QualityRequest, request: Request):
        """Save a field's data quality rules. Saving none clears them; earlier versions are kept."""
        user, p, _ = access(request, pid, "reviewer")
        limit(user, "write")
        e = engine(p)
        target, field = value_field(e, body.target_table, body.target_column)
        author = actor(user, body.author)
        try:
            rules = normalize_quality(body.model_dump(), field.data_type)
            e.feedback.save_quality_rules(target_table=target.id, target_column=field.name, rules=rules, author=author)
        except ValueError as error:
            raise HTTPException(400, str(error))
        p.audit(author, "quality_rules_saved", target=f"{target.id}.{field.name}", rules=quality_summary(rules))
        return quality_view(e, p, target, field)

    # --------------------------------------------------------------- data checks
    def check_view(e, target, role: str) -> dict:
        saved = e.feedback.table_rules().get(target.id)
        plan, reason = build_check(target, e.feedback.quality_rules(),
                                   saved["rules"]["key_columns"] if saved else None)
        if not checks.enabled:
            reason = ("Data checks are off on this server. An administrator turns them on by naming a Databricks "
                      "SQL warehouse in SCHEMA_COMPASS_CHECK_WAREHOUSE.")
        runs = e.feedback.check_runs(target.id)
        latest = runs[0] if runs else None
        return dict(table=target.to_dict(), enabled=checks.enabled, reason=reason, sql=plan["sql"] if plan else None,
                    can_run=bool(checks.enabled and plan and role != "viewer"), latest=latest,
                    stale=bool(latest and plan and latest["fingerprint"] != plan["fingerprint"]),
                    history=[dict(id=r["id"], created_at=r["created_at"], run_by=r["run_by"], rows=r["rows"],
                                  failed=r["failed"]) for r in runs])

    @app.get("/api/projects/{pid}/checks")
    def get_checks(pid: str, table: str, request: Request):
        _, p, role = access(request, pid)
        e = engine(p)
        return check_view(e, target_ref(e, table, None)[0], role)

    @app.post("/api/projects/{pid}/checks")
    def run_checks(pid: str, body: CheckRequest, request: Request):
        """Run a table's data quality rules on the loaded table in Databricks. Only counts come back."""
        user, p, role = access(request, pid, "reviewer")
        if not checks.enabled or check_runner is None:
            raise HTTPException(409, "Data checks are off on this server. An administrator turns them on by naming "
                                     "a Databricks SQL warehouse in SCHEMA_COMPASS_CHECK_WAREHOUSE.")
        limit(user, "check")
        e = engine(p)
        target, _ = target_ref(e, body.target_table, None)
        saved = e.feedback.table_rules().get(target.id)
        plan, reason = build_check(target, e.feedback.quality_rules(),
                                   saved["rules"]["key_columns"] if saved else None)
        if plan is None:
            raise HTTPException(409, reason)
        token = warehouse_token(request, user, "Checks run")
        by = user.email if not user.is_local else "local user"
        try:
            row = check_runner.run(plan["sql"], token)
        except CheckError as error:
            p.audit(by, "check_failed", target=target.id, error=str(error)[:300])
            raise HTTPException(502, str(error))
        result = check_result(plan, row)
        e.feedback.save_check_run(target_table=target.id, result=result, run_by=by)
        p.audit(by, "checks_run", target=target.id, rows=result["rows"], failed=result["failed"])
        if result["failed"]:
            lines = [f"{r['column'] + ': ' if r['column'] else ''}{r['label']} ({r['failing']:,} rows)"
                     for r in result["results"] if r["failing"]]
            notify(p, request, "checks", f"Data checks on {target.name} found {result['failed']} rule"
                   f"{'s' if result['failed'] != 1 else ''} broken in {result['rows']:,} rows",
                   body="\n".join(lines[:10]), view="reviews")
        return check_view(e, target, role)

    @app.get("/api/projects/{pid}/signoffs")
    def get_signoffs(pid: str, table: str, request: Request):
        _, p, role = access(request, pid)
        e = engine(p)
        return signoff_view(e, target_ref(e, table, None)[0], role)

    @app.post("/api/projects/{pid}/signoffs")
    def post_signoff(pid: str, body: SignOffRequest, request: Request):
        """Freeze the table's current mapping as the next numbered version. Needs the owner role."""
        user, p, role = access(request, pid, "owner")
        limit(user, "write")
        e = engine(p)
        target, _ = target_ref(e, body.target_table, None)
        ready = readiness(e, target)
        if ready["open"]:
            raise HTTPException(400, f"{len(ready['open'])} field{'s are' if len(ready['open']) != 1 else ' is'} still "
                                     f"open ({', '.join(ready['open'][:5])}{'…' if len(ready['open']) > 5 else ''}). "
                                     "Settle every field as mapped or no source before signing off.")
        if ready["stale"]:
            raise HTTPException(400, f"Recheck {', '.join(ready['stale'][:5])} first: the metadata changed since "
                                     "they were decided.")
        current = current_snapshot(e, target)
        state = signoff_state(e, target, current=current)
        if state["version"] and not state["changed"]:
            raise HTTPException(400, f"Nothing changed since version {state['version']}.")
        by = actor(user, body.by)
        try:
            saved = e.feedback.sign_off(target_table=target.id, snapshot=current, signed_by=by, note=body.note)
        except ValueError as error:
            raise HTTPException(400, str(error))
        p.audit(by, "table_signed_off", target=target.id, version=saved["version"])
        notify(p, request, "signoff", f"{by} signed off {target.name} as version {saved['version']}",
               body=(body.note or "").strip(), view="reviews")
        return signoff_view(e, target, role)

    @app.get("/api/projects/{pid}/signoffs/compare")
    def compare_signoffs(pid: str, table: str, request: Request, version: int = 0, to: int = 0):
        """What changed between a signed-off version (default the latest) and another version (default now)."""
        _, p, _ = access(request, pid)
        e = engine(p)
        target, _ = target_ref(e, table, None)
        old = e.feedback.signoff(target.id, version or None)
        if old is None:
            raise HTTPException(404, f"{target.name} has no signed-off version{f' {version}' if version else ''}.")
        new = e.feedback.signoff(target.id, to) if to else dict(version=0, snapshot=current_snapshot(e, target))
        if new is None:
            raise HTTPException(404, f"{target.name} has no version {to}.")
        diff = compare(old["snapshot"], new["snapshot"])
        for change in diff["fields"]:
            change["text"] = describe(change)
        return dict(diff, version=old["version"], to=new["version"])

    @app.get("/api/projects/{pid}/signoffs/{version}.xlsx")
    def signoff_xlsx(pid: str, version: int, table: str, request: Request):
        """A signed-off version as Excel: who signed it and the rules, then every field as frozen."""
        _, p, _ = access(request, pid)
        e = engine(p)
        target, _ = target_ref(e, table, None)
        saved = e.feedback.signoff(target.id, version)
        if saved is None:
            raise HTTPException(404, f"{target.name} has no version {version}.")
        sheets = [("Sign-off", ["item", "value"], info_rows(saved)),
                  (target.name, FIELD_COLUMNS, field_rows(saved["snapshot"]))]
        if value_rows(saved["snapshot"]):
            sheets.append(("Value mappings", VALUE_COLUMNS, value_rows(saved["snapshot"])))
        data = workbook(sheets)
        name = re.sub(r"[^A-Za-z0-9_.-]", "_", target.short_name)
        return Response(data, media_type=XLSX,
                        headers={"Content-Disposition": f'attachment; filename="s2t_{name}_v{version}.xlsx"'})

    @app.post("/api/projects/{pid}/map-table")
    def map_table(pid: str, body: MatchRequest, request: Request):
        user, p, role = access(request, pid)
        need_ai(body.rerank, user, role)
        e = engine(p)
        target, _ = resolve(e, body.table, None, body.platform)
        return e.map_table(target, k=3, rerank=body.rerank)

    @app.get("/api/projects/{pid}/map-table.{fmt}")
    def map_table_sheet(pid: str, fmt: str, table: str, request: Request):
        """A table's mapping sheet: recommendations plus recorded decisions, as CSV or Excel."""
        if fmt not in {"csv", "xlsx"}:
            raise HTTPException(404, "Use .csv or .xlsx.")
        _, p, _ = access(request, pid)
        e = engine(p)
        target, _ = resolve(e, table, None)
        result = e.map_table(target, k=3)
        statuses = e.feedback.field_statuses()
        rows = [result_row(c, statuses.get((target.id, c["target"]["column"]["name"]))) for c in result["columns"]]
        name = re.sub(r"[^A-Za-z0-9_.-]", "_", target.name)
        if fmt == "csv":
            return Response(to_csv(rows), media_type="text/csv",
                            headers={"Content-Disposition": f'attachment; filename="s2t_{name}.csv"'})
        data = workbook([(target.name, SHEET_COLUMNS, rows), ("How to review", ["step"], README_ROWS)], editable=True)
        return Response(data, media_type=XLSX, headers={"Content-Disposition": f'attachment; filename="s2t_{name}.xlsx"'})

    @app.post("/api/projects/{pid}/bulk")
    async def bulk(pid: str, request: Request, file: UploadFile = File(...), rerank: bool = Form(False)):
        """Match a list of target tables/columns. A blank column expands to every column of the table."""
        user, p, role = access(request, pid, "reviewer")
        limit(user, "bulk")
        need_ai(rerank, user, role)
        e = engine(p)
        try:
            pairs = bulk_requests(read_table_file(file.filename or "list.csv", await read_upload(file)))
        except (ValueError, KeyError) as error:
            raise HTTPException(400, str(error))
        rows, errors, jobs = [], [], []
        for table_name, column_name in pairs:
            try:
                target, field = resolve(e, table_name, column_name)
            except HTTPException as error:
                errors.append(dict(table=table_name, column=column_name, error=error.detail))
                continue
            jobs += [(target, field)] if field else [(target, c) for c in target.columns]
        if rerank and len(jobs) > MAX_AI_BULK:
            raise HTTPException(400, f"AI review is limited to {MAX_AI_BULK} columns per upload "
                                     f"({len(jobs)} requested). Split the file or turn AI review off.")
        if len(jobs) > 5000:
            raise HTTPException(400, "Bulk uploads are limited to 5,000 columns.")
        statuses = e.feedback.field_statuses()
        for target, field in jobs:
            rows.append(result_row(e.match_column(target, field, k=3, rerank=rerank),
                                   statuses.get((target.id, field.name))))
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        exports = p.root / "exports"
        exports.mkdir(exist_ok=True)
        (exports / f"bulk-{stamp}.csv").write_text(to_csv(rows), encoding="utf-8")
        workspace.sync(exports / f"bulk-{stamp}.csv")
        counts: dict[str, int] = {}
        for row in rows:
            counts[row["decision"]] = counts.get(row["decision"], 0) + 1
        p.audit(user.email, "bulk_mapped", fields=len(rows), ai_review=bool(rerank), export=f"bulk-{stamp}")
        return dict(export=f"bulk-{stamp}", rows=rows, errors=errors, counts=counts)

    @app.get("/api/projects/{pid}/exports/{name}.{fmt}")
    def export(pid: str, name: str, fmt: str, request: Request):
        _, p, _ = access(request, pid)
        if not re.fullmatch(r"bulk-\d{8}-\d{6}", name) or fmt not in {"csv", "xlsx"}:
            raise HTTPException(404, "Export not found.")
        path = p.root / "exports" / f"{name}.csv"
        if not path.exists():
            raise HTTPException(404, "Export not found.")
        if fmt == "csv":
            return FileResponse(path, media_type="text/csv", filename=f"schema-compass-{name}.csv")
        with open(path, newline="", encoding="utf-8") as handle:
            rows = [{k: (v[1:] if v.startswith("'") and v[1:2] in FORMULA_START else v) for k, v in r.items()}
                    for r in csv.DictReader(handle)]
        data = workbook([("Bulk mapping", SHEET_COLUMNS, rows), ("How to review", ["step"], README_ROWS)], editable=True)
        return Response(data, media_type=XLSX,
                        headers={"Content-Disposition": f'attachment; filename="schema-compass-{name}.xlsx"'})

    # -------------------------------------------------------------- reviews
    @app.post("/api/projects/{pid}/feedback")
    def feedback(pid: str, body: FeedbackRequest, request: Request):
        user, p, _ = access(request, pid, "reviewer")
        limit(user, "write")
        e = engine(p)
        review_id = save_decision(e, p, checked_decision(e, body, user))
        e._table_cache.clear()
        return dict(id=review_id)

    @app.post("/api/projects/{pid}/feedback/batch")
    def feedback_batch(pid: str, body: FeedbackBatch, request: Request):
        """Record several decisions at once, e.g. approving every "Use this source" row of a mapped table.
        All are checked first; nothing is saved if any is invalid."""
        user, p, _ = access(request, pid, "reviewer")
        limit(user, "bulk")
        e = engine(p)
        checked = []
        for i, item in enumerate(body.decisions, 1):
            try:
                checked.append(checked_decision(e, item, user))
            except HTTPException as error:
                raise HTTPException(400, f"Decision {i}: {error.detail}")
        ids = [save_decision(e, p, data) for data in checked]
        e._table_cache.clear()
        return dict(saved=len(ids))

    @app.post("/api/projects/{pid}/decisions/import")
    async def import_decisions(pid: str, request: Request, file: UploadFile = File(...)):
        """Record decisions from a reviewed spreadsheet, such as a downloaded mapping sheet with its
        reviewer_status column filled in. Rows with a blank status are skipped."""
        user, p, _ = access(request, pid, "reviewer")
        limit(user, "bulk")
        e = engine(p)
        try:
            rows = read_table_file(file.filename or "review.csv", await read_upload(file), sheet_with="target_table")
        except (ValueError, KeyError) as error:
            raise HTTPException(400, str(error))
        if len(rows) > MAX_IMPORT_ROWS:
            raise HTTPException(400, f"Review sheets are limited to {MAX_IMPORT_ROWS:,} rows.")
        key = lambda h: re.sub(r"[^a-z0-9]+", "_", str(h or "").lower()).strip("_")

        def pick(row: dict, *names: str) -> str:
            for name in names:
                if row.get(name) not in (None, ""):
                    return str(row[name]).strip()
            return ""

        current = e.feedback.field_statuses()

        def unchanged(recorded: dict | None, data: dict) -> bool:  # re-uploading a sheet repeats nothing
            return bool(recorded) and all(str(recorded.get(k) or "") == str(data.get(k) or "") for k in (
                "decision", "source_table", "source_column", "mapping_type", "transformation")) and \
                recorded.get("extra_sources", "") == "|".join(data["extra_sources"])

        saved, skipped, errors = 0, 0, []
        for number, raw in enumerate(rows, 2):  # row 1 is the header
            row = {key(k): v for k, v in raw.items()}
            word = pick(row, "reviewer_status", "status", "review_status", "review", "decision_status")
            decision = DECISION_WORDS.get(word.casefold().replace("_", " ").strip(),
                                          DECISION_WORDS.get(word.casefold()))
            if not decision:
                if word and decision is None:
                    errors.append(dict(row=number, error=f"Unknown status '{word}'."))
                else:
                    skipped += 1
                continue
            source_table = pick(row, "mapped_source_table", "source_table", "suggested_source_table")
            source_column = pick(row, "mapped_source_column", "source_column", "suggested_source_column")
            mapping_type = pick(row, "mapping_type", "type").casefold().replace(" ", "_")
            extras = [x for x in re.split(r"[,;|]\s*", pick(row, "additional_sources", "extra_sources")) if x]
            try:
                item = FeedbackRequest(
                    target_table=pick(row, "target_table", "tgt_table"), target_column=pick(row, "target_column", "tgt_column") or None,
                    source_table="" if decision == "no_source" else source_table,
                    source_column=None if decision == "no_source" else source_column or None,
                    decision=decision, reviewer=pick(row, "reviewer") or "spreadsheet import",
                    note=pick(row, "notes", "note", "comments", "comment")[:2000], mapping_type=mapping_type,
                    transformation=pick(row, "transformation", "load_rule", "rule", "logic")[:4000],
                    extra_sources=extras[:MAX_EXTRA_SOURCES])
                data = checked_decision(e, item, user)
                if unchanged(current.get((data["target_table"], data["target_column"] or "")), data):
                    skipped += 1
                    continue
                save_decision(e, p, data)
                saved += 1
            except HTTPException as error:
                errors.append(dict(row=number, error=str(error.detail)))
            except ValidationError as error:
                errors.append(dict(row=number, error=invalid_fields(error, FeedbackRequest)))
            except ValueError:
                errors.append(dict(row=number, error="This row has a value that can't be read."))
        e._table_cache.clear()
        p.audit(user.email, "decisions_imported", file=file.filename or "", saved=saved, errors=len(errors))
        return dict(saved=saved, skipped=skipped, errors=errors[:50], error_count=len(errors))

    @app.get("/api/projects/{pid}/feedback")
    def feedback_history(pid: str, request: Request, limit: int = 200):
        _, p, _ = access(request, pid)
        return engine(p).feedback.history(max(1, min(limit, 2000)))

    @app.get("/api/projects/{pid}/approved.xlsx")
    def approved_xlsx(pid: str, request: Request):
        """The S2T sheet as Excel: a progress summary, then one sheet per target table."""
        _, p, _ = access(request, pid)
        e = engine(p)
        rows = e.feedback.s2t_rows()
        statuses = e.feedback.field_statuses()
        summary = []
        signed, all_rules = e.feedback.latest_signoffs(), e.feedback.table_rules()
        for t in e.target.tables:
            counts = {s: 0 for s in ("mapped", "no_source", "needs_research")}
            for c in t.columns:
                status = (statuses.get((t.id, c.name)) or {}).get("status")
                if status:
                    counts[status] += 1
            state = signoff_state(e, t, signed[t.id], current_snapshot(e, t, statuses, all_rules)) \
                if t.id in signed else {}
            summary.append(dict(target_table=t.name, fields=len(t.columns), mapped=counts["mapped"],
                                no_source=counts["no_source"], needs_research=counts["needs_research"],
                                to_do=len(t.columns) - sum(counts.values()),
                                signed_off_version=state.get("version") or "", signed_off_by=state.get("signed_by", ""),
                                signed_off_at=state.get("signed_at", ""),
                                changed_since_sign_off=("yes" if state.get("changed") else "no") if state else ""))
        sheets = [("Summary", list(summary[0]) if summary else ["target_table"], summary)]
        saved = e.feedback.table_rules()
        if saved:
            rule_rows = []
            for t in e.target.tables:
                if t.id not in saved:
                    continue
                r = saved[t.id]["rules"]
                rule_rows.append(dict(target_table=t.name, driving_table=f"{display_table(r['driving_table'])} AS "
                                      f"{r['driving_alias']}", joins=join_text(r), filters=r["filters"],
                                      key_columns=", ".join(r["key_columns"]), keep_on_duplicates=r["dedup_order"],
                                      grain=r["grain"], notes=r["notes"], saved_by=saved[t.id]["author"],
                                      saved_at=saved[t.id]["created_at"]))
            sheets.append(("Table rules", RULE_COLUMNS, rule_rows))
        checks = quality_rows(e)
        if checks:
            sheets.append(("Data quality rules", QUALITY_COLUMNS, checks))
        values = value_map_rows(e)
        if values:
            sheets.append(("Value mappings", VALUE_MAP_COLUMNS, values))
        for table in dict.fromkeys(r["target_table"] for r in rows):
            sheets.append((table, S2T_COLUMNS, [r for r in rows if r["target_table"] == table]))
        return Response(workbook(sheets), media_type=XLSX,
                        headers={"Content-Disposition": 'attachment; filename="s2t_mapping.xlsx"'})

    @app.get("/api/projects/{pid}/approved.csv")
    def approved_csv(pid: str, request: Request):
        _, p, _ = access(request, pid)
        e = engine(p)
        path = p.root / "exports" / "approved.csv"
        path.parent.mkdir(exist_ok=True)
        e.feedback.export_s2t(path)
        return FileResponse(path, media_type="text/csv", filename="approved_mappings.csv")

    return app

