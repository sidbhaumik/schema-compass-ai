"""FastAPI service and self-service web UI, organized by mapping project."""
from __future__ import annotations

import io
import re
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .export import bulk_requests, result_row, to_csv
from .security import AuthConfig, Principal, RateLimiter, SecurityMiddleware, require, role_for
from .workspace import Project, Workspace, list_samples, read_table_file

STATIC = Path(__file__).parent / "static"
SAMPLES = Path(__file__).resolve().parent.parent / "samples"
MAX_UPLOAD = 25 * 1024 * 1024
MAX_AI_BULK = 50


class ProjectRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=500)


class MatchRequest(BaseModel):
    table: str
    column: str | None = None
    platform: str | None = None
    k: int = Field(default=5, ge=1, le=20)
    rerank: bool = False


class FeedbackRequest(BaseModel):
    target_table: str
    target_column: str | None = None
    source_table: str
    source_column: str | None = None
    decision: str
    reviewer: str = Field(default="", max_length=120)
    note: str = Field(default="", max_length=2000)
    confidence: float | None = None


class MemberRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    role: str | None = None  # viewer | reviewer | owner; null removes the member


class VisibilityRequest(BaseModel):
    visibility: str


async def read_upload(file: UploadFile) -> bytes:
    data = await file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, "File is larger than 25 MB.")
    if not data:
        raise HTTPException(400, "The file is empty.")
    return data


def create_app(workspace: Workspace, *, embedder=None, reranker=None, samples_dir: Path = SAMPLES,
               auth: AuthConfig | None = None, limiter: RateLimiter | None = None) -> FastAPI:
    app = FastAPI(title="Schema Compass", version=__version__)
    auth = auth or AuthConfig.from_env()
    limiter = limiter or RateLimiter()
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
    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/healthz")
    def health():
        return dict(status="ok", version=__version__)

    @app.get("/api/config")
    def config(request: Request):
        user = who(request)
        return dict(version=__version__, user=None if user.is_local else user.email, auth=auth.mode,
                    is_admin=user.is_admin, can_create=auth.can_create(user),
                    ai_review=getattr(reranker, "model", None),
                    embeddings=getattr(embedder, "model_name", None), max_ai_bulk=MAX_AI_BULK)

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
        workspace.delete(pid)
        return dict(deleted=pid)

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
        return report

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
    def suggest(pid: str, request: Request, q: str = "", table: str = "", limit: int = 12):
        """Typeahead: tables, or columns of a chosen table."""
        _, p, _ = access(request, pid)
        e = engine(p)
        limit = max(1, min(limit, 50))
        term = q.strip().casefold()
        if table.strip():
            try:
                t = e.target.find_table(table)
            except ValueError:
                return []
            return [dict(kind="column", value=c.name, label=c.logical_name or "", detail=c.data_type or "")
                    for c in t.columns if not term or term in c.name.casefold()
                    or term in (c.logical_name or "").casefold()][:limit]
        hits = [t for t in e.target.tables if not term or term in t.name.casefold()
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
            return e.match_table(target, k=body.k, rerank=body.rerank)
        return e.match_column(target, field, k=body.k, rerank=body.rerank)

    @app.post("/api/projects/{pid}/map-table")
    def map_table(pid: str, body: MatchRequest, request: Request):
        user, p, role = access(request, pid)
        need_ai(body.rerank, user, role)
        e = engine(p)
        target, _ = resolve(e, body.table, None, body.platform)
        return e.map_table(target, k=3, rerank=body.rerank)

    @app.get("/api/projects/{pid}/map-table.csv")
    def map_table_csv(pid: str, table: str, request: Request):
        _, p, _ = access(request, pid)
        e = engine(p)
        target, _ = resolve(e, table, None)
        result = e.map_table(target, k=3)
        rows = [result_row(c) for c in result["columns"]]
        name = re.sub(r"[^A-Za-z0-9_.-]", "_", target.name)
        return Response(to_csv(rows), media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="s2t_{name}.csv"'})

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
        for target, field in jobs:
            rows.append(result_row(e.match_column(target, field, k=3, rerank=rerank)))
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

    @app.get("/api/projects/{pid}/exports/{name}.csv")
    def export(pid: str, name: str, request: Request):
        _, p, _ = access(request, pid)
        if not re.fullmatch(r"bulk-\d{8}-\d{6}", name):
            raise HTTPException(404, "Export not found.")
        path = p.root / "exports" / f"{name}.csv"
        if not path.exists():
            raise HTTPException(404, "Export not found.")
        return FileResponse(path, media_type="text/csv", filename=f"schema-compass-{name}.csv")

    # -------------------------------------------------------------- reviews
    @app.post("/api/projects/{pid}/feedback")
    def feedback(pid: str, body: FeedbackRequest, request: Request):
        user, p, _ = access(request, pid, "reviewer")
        limit(user, "write")
        e = engine(p)
        data = body.model_dump()
        if not user.is_local:  # behind sign-in, decisions are always recorded under the signed-in user
            data["reviewer"] = user.email
        try:
            review_id = e.feedback.record(**data)
        except ValueError as error:
            raise HTTPException(400, str(error))
        e._table_cache.clear()
        p.audit(data["reviewer"], "decision_recorded", decision=data["decision"],
                target=f"{data['target_table']}.{data['target_column'] or ''}".rstrip("."),
                source=f"{data['source_table']}.{data['source_column'] or ''}".rstrip("."))
        return dict(id=review_id)

    @app.get("/api/projects/{pid}/feedback")
    def feedback_history(pid: str, request: Request, limit: int = 200):
        _, p, _ = access(request, pid)
        return engine(p).feedback.history(max(1, min(limit, 2000)))

    @app.get("/api/projects/{pid}/approved.csv")
    def approved_csv(pid: str, request: Request):
        _, p, _ = access(request, pid)
        e = engine(p)
        path = p.root / "exports" / "approved.csv"
        path.parent.mkdir(exist_ok=True)
        e.feedback.export_s2t(path)
        return FileResponse(path, media_type="text/csv", filename="approved_mappings.csv")

    return app

