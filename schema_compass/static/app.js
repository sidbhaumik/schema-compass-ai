const $ = s => document.querySelector(s);
const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const store = { get(k){ try { return localStorage.getItem(k); } catch { return null; } }, set(k,v){ try { localStorage.setItem(k,v); } catch {} } };
const S = { config: {}, projects: [], pid: null, project: null, result: null };
const DECISION_COLOR = { use: "use", review: "review", research: "research", no_source: "no_source" };

async function api(path, opts = {}) {
  const headers = { "X-Schema-Compass": "1", ...(opts.body instanceof FormData ? {} : { "Content-Type": "application/json" }) };
  const res = await fetch(path, { ...opts, headers });
  if (!res.ok) { let m = res.statusText; try { m = (await res.json()).detail || m; } catch {} const e = new Error(m); e.status = res.status; throw e; }
  return res.json();
}
const P = path => `/api/projects/${encodeURIComponent(S.pid)}${path}`;
const RANKS = { viewer: 0, reviewer: 1, owner: 2 };
const can = role => RANKS[S.project?.my_role || "viewer"] >= RANKS[role];
function applyRole() {
  const ai = !!S.config.ai_review;
  $("#aiToggle").disabled = !ai || !can("reviewer");
  $("#bulkAi").disabled = !ai || !can("reviewer");
  $("#bulkUploadCard").classList.toggle("hide", !!S.project && !can("reviewer"));
  ["#dangerCard", "#backupCard"].forEach(s => $(s).classList.toggle("hide", !S.project || !can("owner")));
  $("#newProjectBtn").classList.toggle("hide", !S.config.can_create);
  const role = S.project?.my_role;
  $("#userChip").innerHTML = S.config.user ? `<b>${esc(S.config.user)}</b>${role ? ` <span class="role">${esc(role)}</span>` : ""}` : "";
}
const plural = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`;
function toast(msg) { const t = document.createElement("div"); t.className = "toast"; t.textContent = msg; document.body.append(t); setTimeout(() => t.remove(), 2600); }
function busy(el, msg) { el.innerHTML = `<div class="card empty">${esc(msg)}</div>`; }

/* ---------------- routing ---------------- */
function route() {
  const view = (location.hash || "#find").slice(1).split("?")[0];
  document.querySelectorAll("[data-view]").forEach(s => s.classList.toggle("hide", s.dataset.view !== view));
  document.querySelectorAll("nav.views a").forEach(a => {
    if (a.getAttribute("href") === "#" + view) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
  });
  if (view === "reviews") loadReviews();
  if (view === "setup") renderSetup();
  if (view === "sources") loadSources();
}
window.addEventListener("hashchange", async () => { if (!(await followLink())) route(); });

/* Links in notifications: #find?project=…&table=…&column=… opens that field, #reviews?project=… a view. */
async function followLink() {
  const [view, query] = (location.hash || "").slice(1).split("?");
  const link = new URLSearchParams(query || ""), pid = link.get("project");
  if (!pid) return false;
  history.replaceState(null, "", `#${view || "find"}`);
  if (pid !== S.pid) {
    if (!(S.projects || []).some(p => p.id === pid)) { toast("That link is for a project you can't open."); route(); return true; }
    S.pid = pid; $("#projectSel").value = pid; await loadProject();
  } else route();
  if (link.get("table") && S.project?.ready) {
    $("#tTable").value = link.get("table"); $("#tColumn").value = link.get("column") || "";
    $("#findForm").requestSubmit();
  }
  return true;
}

/* ---------------- projects ---------------- */
async function loadProjects(selectId) {
  S.projects = await api("/api/projects");
  const sel = $("#projectSel");
  sel.innerHTML = S.projects.map(p => `<option value="${esc(p.id)}">${esc(p.name)}</option>`).join("") || `<option value="">No projects</option>`;
  const wanted = selectId || store.get("project");
  S.pid = S.projects.some(p => p.id === wanted) ? wanted : (S.projects[0] || {}).id || null;
  if (S.pid) sel.value = S.pid;
  await loadProject();
}
async function loadProject() {
  if (!S.pid) { S.project = null; location.hash = "#setup"; renderSetup(); return; }
  store.set("project", S.pid);
  S.project = await api(P(""));
  $("#findOut").innerHTML = ""; $("#bulkOut").innerHTML = ""; $("#tableProgress").innerHTML = ""; S.bulk = null; S.progressTable = null; S.queue = null; renderQueueBar();
  S.srcTable = null; $("#srcDetail").innerHTML = ""; $("#srcFilter").value = "";
  ["#tTable", "#tColumn", "#mapTable"].forEach(s => $(s).value = "");
  renderExamples();
  applyRole();
  if (!S.project.ready && location.hash !== "#setup") location.hash = "#setup";
  route();
}
$("#projectSel").addEventListener("change", e => { S.pid = e.target.value; loadProject(); });
$("#newProjectBtn").addEventListener("click", async () => {
  $("#pName").value = ""; $("#pDesc").value = ""; $("#backupMsg").textContent = ""; $("#projectDlg").showModal();
  try {
    const samples = await api("/api/samples");
    $("#sampleList").innerHTML = samples.map(m => `<div class="sample"><div class="info"><b>${esc(m.name)}</b><span class="muted small">${esc(m.tagline)}</span>
      <div class="tags">${(m.features || []).slice(0, 4).map(f => `<span>${esc(f)}</span>`).join("")}</div></div>
      <a class="btn sm" href="/api/samples/${encodeURIComponent(m.id)}.zip" download>Download files</a>
      <button type="button" class="sm primary" data-sample="${esc(m.id)}">Create</button></div>`).join("") || `<p class="muted small">No samples are installed on this server.</p>`;
  } catch { $("#sampleList").innerHTML = ""; }
});
$("#sampleList").addEventListener("click", async e => {
  const b = e.target.closest("[data-sample]"); if (!b) return;
  b.disabled = true; b.textContent = "Creating…";
  try {
    const p = await api(`/api/samples/${encodeURIComponent(b.dataset.sample)}/projects`, { method: "POST" });
    $("#projectDlg").close("cancel"); location.hash = "#find"; await loadProjects(p.id);
    toast(`${p.name} is ready. Try one of the suggested searches.`);
  } catch (err) { toast(err.message); b.disabled = false; b.textContent = "Create"; }
});
$("#backupFile").addEventListener("change", async e => {
  const file = e.target.files[0], msg = $("#backupMsg"); if (!file) return;
  e.target.value = ""; e.target.disabled = true; msg.textContent = `Restoring ${file.name}…`;
  const fd = new FormData(); fd.append("file", file);
  try {
    const p = await api("/api/backups/restore", { method: "POST", body: fd });
    $("#projectDlg").close("cancel"); location.hash = "#setup"; await loadProjects(p.id); toast(`${p.name} is restored.`);
  } catch (err) { msg.innerHTML = `<span class="err">${esc(err.message)}</span>`; }
  e.target.disabled = false;
});
$("#projectDlg").addEventListener("close", async () => {
  if ($("#projectDlg").returnValue !== "ok" || !$("#pName").value.trim()) return;
  try { const p = await api("/api/projects", { method: "POST", body: JSON.stringify({ name: $("#pName").value, description: $("#pDesc").value }) });
    location.hash = "#setup"; await loadProjects(p.id); toast("Project created. Upload metadata to begin."); } catch (e) { toast(e.message); }
});
$("#deleteProject").addEventListener("click", async () => {
  if (!S.pid || !confirm(`Delete project "${S.project.name}"? Nobody will see it, but an owner can bring it back from Project setup.`)) return;
  await api(P(""), { method: "DELETE" }); store.set("project", ""); await loadProjects(); toast("Project deleted.");
});
async function renderDeleted() {
  const card = $("#deletedCard"); let list = [];
  try { list = await api("/api/deleted-projects"); } catch { /* the rest of the page still works */ }
  card.classList.toggle("hide", !list.length);
  card.innerHTML = !list.length ? "" : `<details class="more"><summary>Deleted projects (${list.length})</summary><table class="grid small" style="margin-top:10px"><tbody>${list.map(d => `<tr><td><b>${esc(d.name)}</b></td>
    <td class="muted">Deleted ${esc(d.deleted_at.slice(0, 10))}${d.deleted_by ? ` by ${esc(d.deleted_by)}` : ""}</td>
    <td style="text-align:right"><button class="sm" data-undelete="${esc(d.id)}" aria-label="Bring back ${esc(d.name)}">Bring back</button></td></tr>`).join("")}</tbody></table></details>`;
}
$("#deletedCard").addEventListener("click", async e => {
  const b = e.target.closest("[data-undelete]"); if (!b) return; b.disabled = true;
  try { const p = await api(`/api/deleted-projects/${encodeURIComponent(b.dataset.undelete)}/restore`, { method: "POST" }); await loadProjects(p.id); toast(`${p.name} is back.`); }
  catch (err) { toast(err.message); b.disabled = false; }
});

/* ---------------- typeahead ---------------- */
function typeahead(input, fetcher, onPick, fill) {
  const wrap = input.parentElement; let list = null, items = [], idx = -1, timer;
  const close = () => { list?.remove(); list = null; idx = -1; input.setAttribute("aria-expanded", "false"); };
  const render = () => {
    close(); if (!items.length) return;
    list = document.createElement("ul"); list.setAttribute("role", "listbox");
    list.innerHTML = items.map((it, i) => `<li role="option" data-i="${i}" aria-selected="${i === idx}"><span><span class="v">${esc(it.value)}</span>${it.label ? `<br><span class="muted small">${esc(it.label)}</span>` : ""}</span><span class="d">${esc(it.detail || "")}${it.columns ? `<br>${it.columns} cols` : ""}</span></li>`).join("");
    list.addEventListener("mousedown", e => { const li = e.target.closest("li"); if (li) { e.preventDefault(); pick(+li.dataset.i); } });
    wrap.append(list); input.setAttribute("aria-expanded", "true");
  };
  const pick = i => { if (fill) fill(input, items[i]); else input.value = items[i].value; close(); onPick && onPick(items[i]); };
  const load = async () => { try { items = await fetcher(input.value); } catch { items = []; } idx = -1; if (document.activeElement === input) render(); };
  input.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(load, 120); });
  input.addEventListener("focus", load);
  input.addEventListener("blur", () => setTimeout(close, 120));
  input.addEventListener("keydown", e => {
    if (!list) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); idx = (idx + (e.key === "ArrowDown" ? 1 : -1) + items.length) % items.length; render(); }
    else if (e.key === "Enter" && idx >= 0) { e.preventDefault(); pick(idx); }
    else if (e.key === "Escape") close();
  });
}
const suggestTables = q => S.project?.ready ? api(P(`/suggest?q=${encodeURIComponent(q)}`)) : Promise.resolve([]);
typeahead($("#tTable"), suggestTables, () => { $("#tColumn").value = ""; $("#tColumn").focus(); });
typeahead($("#tColumn"), q => $("#tTable").value && S.project?.ready ? api(P(`/suggest?table=${encodeURIComponent($("#tTable").value)}&q=${encodeURIComponent(q)}`)) : Promise.resolve([]));
typeahead($("#mapTable"), suggestTables);

/* ---------------- find ---------------- */
function renderExamples() {
  const ex = S.project?.examples || [];
  $("#examples").innerHTML = ex.length ? `<span class="muted small" style="align-self:center">Try:</span>` + ex.map(e => `<button type="button" class="chip" data-t="${esc(e.table)}" data-c="${esc(e.column || "")}" title="${esc(e.what || "")}">${esc(e.table.split(".").pop())}${e.column ? "." + esc(e.column) : ""}</button>`).join("") : "";
}
$("#examples").addEventListener("click", e => { const b = e.target.closest("button"); if (!b) return; $("#tTable").value = b.dataset.t; $("#tColumn").value = b.dataset.c; $("#findForm").requestSubmit(); });

$("#findForm").addEventListener("submit", async e => {
  e.preventDefault();
  const ai = $("#aiToggle").checked;
  busy($("#findOut"), ai ? "Searching and asking Claude to review the shortlist…" : "Searching source metadata and team knowledge…");
  try {
    const r = await api(P("/match"), { method: "POST", body: JSON.stringify({ table: $("#tTable").value, column: $("#tColumn").value || null, k: 5, rerank: ai }) });
    renderResult(r);
  } catch (err) { $("#findOut").innerHTML = `<div class="card err">${esc(err.message)}</div>`; }
});

const sourceName = c => c.source_table.name + (c.source_column ? "." + c.source_column.name : "");
function describe(item) { return [item.logical_name, item.data_type, item.length ? `length ${item.length}` : ""].filter(Boolean).map(esc).join(" · "); }

const STATUS = {
  mapped: { label: "Mapped", color: "use" }, no_source: { label: "No source", color: "no_source" },
  needs_research: { label: "Needs research", color: "research" }, todo: { label: "To do", color: "review" },
};
const statusPill = s => { const x = STATUS[s] || STATUS.todo; return `<span class="pill" style="color:var(--${x.color});background:var(--${x.color}-bg)">${esc(x.label)}</span>`; };
// Who "me" is: the signed-in user, or the name typed in single-user mode.
const me = () => S.config.user || store.get("reviewer") || "";
function profileLine(pr) {
  if (!pr) return "";
  const n = v => Number(v).toLocaleString();
  const bits = [pr.row_count != null ? `${n(pr.row_count)} rows` : "", pr.null_pct != null ? `${pr.null_pct}% empty` : "",
    pr.distinct_count != null ? `${n(pr.distinct_count)} distinct` : "", pr.min_value || pr.max_value ? `${pr.min_value || "?"} to ${pr.max_value || "?"}` : "",
    pr.samples?.length ? `e.g. ${pr.samples.join(", ")}` : ""].filter(Boolean);
  return bits.length ? `<div class="profile small"><b>Profile</b> ${esc(bits.join(" · "))}</div>` : "";
}
const TYPES = {
  approved: [["direct", "Direct: copy as is"], ["transformed", "Transformed: cast, clean or reformat"], ["lookup", "Lookup: translate codes through a reference table"], ["combined", "Combined from several source columns"]],
  no_source: [["not_populated", "Not populated: leave empty"], ["constant", "Constant or default value"], ["generated", "Generated key or sequence"], ["derived", "Derived from other target fields"]],
};
const tableName = id => String(id || "").split(":").pop();
function recordedLine(rec) {
  if (!rec) return "";
  const src = rec.source_table ? `${tableName(rec.source_table)}.${rec.source_column}` : "";
  const extra = rec.extra_sources ? ` + ${rec.extra_sources.split("|").join(", ")}` : "";
  return `<div class="recorded">${statusPill(rec.status)} <b>Decision on record:</b> ${rec.status === "mapped" ? `from <span class="mono">${esc(src + extra)}</span>` : rec.status === "no_source" ? "no source in the source system" : `needs research${src ? ` (<span class="mono">${esc(src)}</span>)` : ""}`}${rec.mapping_type ? ` · ${esc(rec.mapping_type.replace("_", " "))}` : ""} · ${esc(rec.reviewer)}, ${esc(rec.created_at.slice(0, 10))}
    ${rec.transformation ? `<div class="small">Load rule: <code>${esc(rec.transformation)}</code></div>` : ""}${rec.note ? `<div class="small muted">${esc(rec.note)}</div>` : ""}
    ${rec.quality || can("reviewer") ? `<div class="small" style="margin-top:4px">Quality rules: <span data-quality-summary>${esc(rec.quality || "none")}</span> <button type="button" class="linkish" data-quality-t="${esc(rec.target_table)}" data-quality-c="${esc(rec.target_column)}">${rec.quality ? "View or edit" : "Add rules"}</button></div>` : ""}
    ${rec.status === "mapped" && (rec.value_map || can("reviewer")) ? `<div class="small" style="margin-top:4px">Value mapping: <span data-values-summary>${esc(rec.value_map || "none")}</span> <button type="button" class="linkish" data-values-t="${esc(rec.target_table)}" data-values-c="${esc(rec.target_column)}">${rec.value_map ? "View or edit" : "Add codes to translate"}</button></div>` : ""}
    ${rec.problems?.length ? `<div class="warnbox"><b>Recheck this decision.</b> The metadata changed since it was recorded:<ul class="problems">${rec.problems.map(x => `<li>${esc(x)}</li>`).join("")}</ul></div>` : ""}</div>`;
}
const problemList = ps => ps?.length ? `<ul class="problems small">${ps.map(x => `<li>${esc(x)}</li>`).join("")}</ul>` : "";
const xlsx = url => url.replace(/\.csv(\?|$)/, ".xlsx$1");

function renderResult(r) {
  S.result = r;
  renderQueueBar();
  const a = r.advice, rec = r.recommendation, t = r.target, top = r.candidates[0];
  const tItem = t.column || t.table;
  const color = DECISION_COLOR[a.decision];
  const reviewer = can("reviewer");
  const canDecide = top && a.decision !== "no_source" && reviewer;
  const sameName = (a, b) => (a || "").toLowerCase() === (b || "").toLowerCase();
  const example = (S.project?.examples || []).find(e => sameName(e.table, t.table.name) && sameName(e.column, t.column ? t.column.name : ""));
  const decision = `
  ${example ? `<div class="card small" style="padding:10px 16px"><b>Sample walkthrough:</b> ${esc(example.what)}</div>` : ""}
  <div class="card decision" style="--dc:var(--${color})">
    ${recordedLine(r.recorded)}
    <div class="label">${esc(a.label)}</div>
    <div class="headline">${esc(a.headline)}</div>
    <div class="target-line">For <span class="mono">${esc(t.table.name)}${t.column ? "." + esc(t.column.name) : ""}</span>${describe(tItem) ? " · " + describe(tItem) : ""}${tItem.description ? ` — ${esc(tItem.description)}` : ""}</div>
    ${profileLine(t.profile)}
    <div class="meter"><b>${Math.round(rec.confidence)}</b><span class="muted small">/ 100 confidence</span><div class="track"><div class="fill" style="width:${Math.min(100, rec.confidence)}%"></div></div></div>
    ${top && canDecide ? `<div class="small muted">Source: ${describe(top.source_column || top.source_table)}${(top.source_column || top.source_table).description ? " — " + esc((top.source_column || top.source_table).description) : ""}</div>${profileLine(top.profile)}` : ""}
    <div class="cols2">
      <div><h3>Why</h3><ul class="list">${a.why.map(x => `<li>${esc(x)}</li>`).join("")}</ul></div>
      <div><h3>${a.decision === "no_source" ? "What to do next" : "Check before using"}</h3>${a.checks.length ? `<ul class="list checks">${a.checks.map(x => `<li>${esc(x)}</li>`).join("")}</ul>` : `<p class="muted small" style="margin:0">Nothing flagged. A quick look at sample values is still good practice.</p>`}</div>
    </div>
    ${rec.summary ? `<div class="ai"><b>AI review:</b> ${esc(rec.summary)}${rec.transformation ? `<br><b>Load rule:</b> <code>${esc(rec.transformation)}</code>` : ""}</div>` : ""}
    ${(r.warnings || []).map(w => `<div class="warnbox"><b>From your documents:</b> ${esc(w.snippet || w.summary)} <span class="muted">(${esc(w.source)})</span></div>`).join("")}
    ${reviewer ? `<div class="actions">${canDecide ? `<button class="primary" data-decide="approved" data-rank="1">Approve this mapping</button><button data-decide="rejected" data-rank="1">Reject</button><button class="ghost" data-decide="needs_research" data-rank="1">Needs research</button>` : ""}
      <button data-pick-source="1">${canDecide ? "Use a different source…" : "Choose the source yourself…"}</button>${t.column ? `<button class="ghost" data-decide="no_source">No source needed</button>` : ""}</div>` : ""}
    <details class="trace" style="margin-top:14px"><summary>How we found this</summary><ol class="steps">${r.trace.map(s => `<li><b>${esc(s.step)}</b><span class="muted small">${esc(s.detail)}</span></li>`).join("")}</ol></details>
  </div>`;
  const cands = r.candidates.map(c => `
    <div class="cand">
      <div class="cand-h"><div class="mono"><b>#${c.rank}</b> ${esc(sourceName(c))}</div><div><span class="pill" style="color:var(--${c.band});background:var(--${c.band}-bg)">${c.band}</span> <b>${c.score.toFixed(0)}</b></div></div>
      <div class="bar"><span style="width:${Math.min(100, c.score)}%"></span></div>
      <div class="small muted">${describe(c.source_column || c.source_table)}${(c.source_column || c.source_table).description ? " — " + esc((c.source_column || c.source_table).description) : ""}</div>
      ${profileLine(c.profile)}
      ${c.llm ? `<div class="ai small"><b>AI:</b> ${esc(c.llm.verdict.replace("_", " "))} (${c.llm.confidence}) — ${esc(c.llm.rationale)}</div>` : ""}
      <details class="more" style="margin-top:6px"><summary>Details</summary>
        <ul class="list small">${c.reasons.filter(x => !c.evidence.some(e => e.summary === x)).map(x => `<li>${esc(x)}</li>`).join("")}${c.issues.map(x => `<li class="err">${esc(x)}</li>`).join("")}</ul>
        ${c.evidence.map(e => `<div class="ev ${e.strength > 0 ? "pos" : "neg"}"><b>${esc(e.kind.toUpperCase())}</b> · ${esc(e.summary)} <span class="muted">(${esc(e.source)})</span>${e.snippet ? `<q>${esc(e.snippet)}</q>` : ""}</div>`).join("")}
      </details>
      ${(c.rank > 1 || !canDecide) && reviewer ? `<div class="actions" style="margin-top:8px"><button class="sm" data-decide="approved" data-rank="${c.rank}">${c.rank > 1 ? "Approve instead" : "Approve anyway"}</button><button class="sm ghost" data-decide="rejected" data-rank="${c.rank}">Reject</button></div>` : ""}
    </div>`).join("");
  const ctx = r.context.length ? r.context.map(c => `<div class="ctx"><b>${esc(c.title)}</b><div class="muted small">${esc(c.kind)} · relevance ${(c.score * 100).toFixed(0)}%</div><pre>${esc(c.text)}</pre></div>`).join("") : `<p class="muted small">No related passages. Add S2T sheets, Slack exports or notes in Project setup to strengthen recommendations.</p>`;
  $("#findOut").innerHTML = `<div class="layout"><div>${decision}<div class="card" id="discussion">${discussionHtml(r.discussion)}</div><div class="card"><h2>All candidates</h2>${cands || '<div class="empty">No candidates.</div>'}</div></div><aside class="card"><h2>Related team knowledge</h2>${ctx}</aside></div>`;
}

/* ---------------- discussion: comments and assignment per field ---------------- */
function discussionHtml(d) {
  if (!d) return "";
  const reviewer = can("reviewer"), a = d.assignee;
  return `<div class="row" style="margin-bottom:6px"><h2 style="margin:0">Discussion</h2><span class="spacer"></span>
    <span class="small">${a ? `Assigned to <b>${esc(a.assignee)}</b> <span class="muted">by ${esc(a.assigned_by)}, ${esc(a.created_at.slice(0, 10))}</span>` : `<span class="muted">Not assigned</span>`}</span>
    ${reviewer ? `<button class="sm" data-assign-open>${a ? "Reassign…" : "Assign…"}</button>` : ""}</div>
    ${reviewer ? `<form class="row hide" id="assignForm" style="margin-bottom:10px"><label for="assignTo" class="hide">Assign to</label><input id="assignTo" maxlength="120" style="max-width:260px" placeholder="${S.config.user ? "Their email address" : "Their name"}" value="${esc(a?.assignee || "")}">
      <button class="sm primary">Assign</button>${me() ? `<button type="button" class="sm" data-assign-me>Assign to me</button>` : ""}${a ? `<button type="button" class="sm ghost" data-unassign>Unassign</button>` : ""}</form>` : ""}
    ${d.comments.length ? `<ol class="comments">${d.comments.map(c => `<li><div class="small"><b>${esc(c.author)}</b> <span class="muted">${esc(c.created_at.slice(0, 16).replace("T", " "))}</span></div><div class="cbody">${esc(c.body)}</div></li>`).join("")}</ol>`
      : `<p class="muted small" style="margin:0 0 8px">No comments yet. Ask a question or note what you found, so the next person has the context.</p>`}
    ${reviewer ? `<form id="commentForm">${S.config.user ? "" : `<label for="commentWho">Your name</label><input id="commentWho" maxlength="120" value="${esc(me())}" style="max-width:260px;margin-bottom:6px" required>`}
      <label for="commentBody" class="hide">Comment</label><textarea id="commentBody" rows="2" maxlength="2000" placeholder="Ask a question or add context for this field" required></textarea>
      <div class="row" style="margin-top:6px"><span class="muted small">Everyone on the project can see comments. Press <kbd>c</kbd> to write one.</span><span class="spacer"></span><button class="sm primary">Add comment</button></div></form>` : ""}`;
}
const fieldRef = () => { const t = S.result.target; return { target_table: t.table.id, target_column: t.column ? t.column.name : null }; };
async function saveDiscussion(path, body, done) {
  try {
    const d = await api(P(path), { method: "POST", body: JSON.stringify({ ...fieldRef(), ...body }) });
    S.result.discussion = d; $("#discussion").innerHTML = discussionHtml(d); toast(done);
  } catch (err) { toast(err.message); }
}
const assign = name => saveDiscussion("/assign", { assignee: name, by: me() || $("#commentWho")?.value || "" }, name ? `Assigned to ${name}.` : "Unassigned.");
$("#findOut").addEventListener("submit", e => {
  e.preventDefault();
  if (e.target.id === "assignForm") { assign($("#assignTo").value.trim()); return; }
  if (e.target.id !== "commentForm") return;
  const author = S.config.user || $("#commentWho").value.trim();
  if (!S.config.user) store.set("reviewer", author);
  saveDiscussion("/comments", { body: $("#commentBody").value, author }, "Comment added.");
});
$("#findOut").addEventListener("click", e => {
  const vb = e.target.closest("[data-values-t]"); if (vb) { openValues(vb.dataset.valuesT, vb.dataset.valuesC); return; }
  const qb = e.target.closest("[data-quality-t]"); if (qb) { openQuality(qb.dataset.qualityT, qb.dataset.qualityC); return; }
  if (e.target.closest("[data-assign-open]")) { $("#assignForm").classList.toggle("hide"); $("#assignTo").focus(); }
  else if (e.target.closest("[data-assign-me]")) assign(me());
  else if (e.target.closest("[data-unassign]")) assign("");
});

/* ---------------- decisions ---------------- */
// pending: { decision, target: {table, column}, source: {table, column} | null, score, rule, after }
let pending = null;
function openDecision(p) {
  pending = p;
  const d = p.decision, withRule = d === "approved" || d === "no_source";
  $("#dlgTitle").textContent = { approved: "Approve mapping", rejected: "Reject mapping", needs_research: "Mark as needs research", no_source: "Confirm there's no source" }[d];
  $("#dlgPair").textContent = `${tableName(p.target.table)}${p.target.column ? "." + p.target.column : ""}  ←  ${p.source ? tableName(p.source.table) + (p.source.column ? "." + p.source.column : "") : "(no source)"}`;
  $("#ruleWrap").classList.toggle("hide", !withRule);
  $("#extraWrap").classList.toggle("hide", d !== "approved" || !p.target.column);
  if (withRule) {
    $("#mapType").innerHTML = `<option value="">Not specified</option>` + TYPES[d].map(([v, l]) => `<option value="${v}">${esc(l)}</option>`).join("");
    $("#mapType").value = d === "approved" && p.rule ? "transformed" : "";
    $("#ruleLabel").firstChild.textContent = d === "no_source" ? "Value or rule " : "Load rule ";
    $("#rule").placeholder = d === "no_source" ? "e.g. NULL, 'USD', or how the value is derived" : "e.g. TRIM(FIRST_NM) || ' ' || TRIM(LAST_NM)";
  }
  $("#rule").value = p.rule || ""; $("#extraSrc").value = "";
  $("#whoWrap").classList.toggle("hide", !!S.config.user);
  $("#who").value = store.get("reviewer") || ""; $("#who").required = !S.config.user; $("#why").value = "";
  $("#decisionDlg").showModal();
}
async function postDecision(body) {
  return api(P("/feedback"), { method: "POST", body: JSON.stringify({ reviewer: S.config.user || store.get("reviewer") || "", ...body }) });
}
$("#mapType").addEventListener("change", e => { if (e.target.value === "combined") $("#extraSrc").focus(); });
typeahead($("#extraSrc"), q => { const last = q.split(",").pop().trim(); return last.length > 1 ? api(P(`/sources?q=${encodeURIComponent(last)}&limit=8`)) : Promise.resolve([]); },
  null, (input, item) => { const parts = input.value.split(","); parts[parts.length - 1] = " " + item.value; input.value = parts.join(",").replace(/^\s+/, "") + ", "; });
$("#decisionDlg").addEventListener("close", async () => {
  if ($("#decisionDlg").returnValue !== "ok" || !pending) return;
  if (!S.config.user) store.set("reviewer", $("#who").value);
  const p = pending, d = p.decision, withRule = d === "approved" || d === "no_source";
  try {
    await postDecision({ target_table: p.target.table, target_column: p.target.column || null,
      source_table: p.source ? p.source.table : "", source_column: p.source ? p.source.column || null : null,
      decision: d, reviewer: $("#who").value, note: $("#why").value, confidence: p.score ?? null,
      mapping_type: withRule ? $("#mapType").value : "", transformation: withRule ? $("#rule").value : "",
      extra_sources: d === "approved" ? $("#extraSrc").value.split(",").map(x => x.trim()).filter(Boolean) : [] });
    toast("Decision saved."); p.after && p.after();
  } catch (err) { toast(err.message); }
});
const refind = () => $("#findForm").requestSubmit();
// After a decision: in the review queue, a settled field moves on to the next one; a rejection
// re-runs the search so the next-best source comes up. Outside the queue, refresh the result.
const afterDecision = d => () => (d !== "rejected" && onQueueField() ? queueMove(1) : refind());
$("#findOut").addEventListener("click", e => {
  if (e.target.closest("[data-queue-exit]")) { exitQueue(); $("#findOut").innerHTML = ""; return; }
  if (!S.result) return;
  const t = S.result.target, target = { table: t.table.id, column: t.column ? t.column.name : null };
  if (e.target.closest("[data-pick-source]")) { pickSource(target, afterDecision("approved")); return; }
  const b = e.target.closest("[data-decide]"); if (!b) return;
  if (b.dataset.decide === "no_source") { openDecision({ decision: "no_source", target, source: null, after: afterDecision("no_source") }); return; }
  const c = S.result.candidates.find(x => x.rank === +b.dataset.rank);
  const rule = c.rank === 1 ? S.result.recommendation.transformation : "";
  openDecision({ decision: b.dataset.decide, target, score: c.score, rule, after: afterDecision(b.dataset.decide),
    source: { table: c.source_table.id, column: c.source_column ? c.source_column.name : null } });
});

/* ---------------- review queue and keyboard shortcuts ---------------- */
// S.queue = { label, fields: [{table, column}], i }
const lastPart = v => String(v || "").split(":").pop().split(".").pop().toLowerCase();
function onQueueField() {
  const q = S.queue, r = S.result; if (!q || !r || q.i >= q.fields.length) return false;
  const f = q.fields[q.i];
  return lastPart(f.table) === lastPart(r.target.table.name) && (f.column || "").toLowerCase() === (r.target.column ? r.target.column.name.toLowerCase() : "");
}
function startQueue(label, fields) {
  if (!fields.length) { toast("Nothing left to review here."); return; }
  S.queue = { label, fields, i: 0 };
  location.hash = "#find"; openQueueField();
}
function openQueueField() {
  const f = S.queue.fields[S.queue.i];
  $("#tTable").value = f.table; $("#tColumn").value = f.column || "";
  renderQueueBar(); refind(); window.scrollTo({ top: 0, behavior: "smooth" });
}
function queueMove(step) {
  const q = S.queue; if (!q) return;
  q.i = Math.max(0, Math.min(q.fields.length, q.i + step));
  if (q.i < q.fields.length) { openQueueField(); return; }
  renderQueueBar(); S.result = null;
  $("#findOut").innerHTML = `<div class="card"><h2>Queue finished</h2><p>You went through all ${plural(q.fields.length, "field")} in ${esc(q.label)}.</p>
    <div class="actions"><a class="btn primary" href="#reviews">See progress</a><button data-queue-exit>Close the queue</button></div></div>`;
}
function exitQueue() { S.queue = null; renderQueueBar(); }
function renderQueueBar() {
  const q = S.queue, bar = $("#queueBar");
  bar.classList.toggle("hide", !q); if (!q) { bar.innerHTML = ""; return; }
  const n = q.fields.length, done = q.i >= n, f = q.fields[Math.min(q.i, n - 1)];
  bar.innerHTML = `<b>Review queue</b><span>${esc(q.label)} · ${done ? `all ${n} done` : `field ${q.i + 1} of ${n}: <span class="mono">${esc(f.column || tableName(f.table))}</span>`}</span><span class="spacer"></span>
    <button class="sm" data-q="-1" ${q.i === 0 ? "disabled" : ""} title="Previous field (←)">Previous</button>${done ? "" : `<button class="sm" data-q="1" title="Skip to the next field (s or →)">Skip</button>`}<button class="sm ghost" data-q="exit">Exit queue</button>
    <span class="muted small">Press <kbd>?</kbd> for shortcuts</span><div class="qbar"><span style="width:${100 * Math.min(q.i, n) / n}%"></span></div>`;
}
$("#queueBar").addEventListener("click", e => {
  const b = e.target.closest("[data-q]"); if (!b) return;
  if (b.dataset.q === "exit") exitQueue(); else queueMove(+b.dataset.q);
});
const queueFields = (columns, table) => [...columns.filter(c => c.status === "todo"), ...columns.filter(c => c.status === "needs_research")].map(c => ({ table, column: c.column }));
document.addEventListener("keydown", e => {
  if (e.ctrlKey || e.metaKey || e.altKey || document.querySelector("dialog[open]")) return;
  if (e.target.closest?.("input, textarea, select, [contenteditable]")) return;
  if ((location.hash || "#find") !== "#find") return;
  if (e.key === "?") { e.preventDefault(); $("#keysDlg").showModal(); return; }
  if (S.queue && (e.key === "s" || e.key === "ArrowRight")) { e.preventDefault(); queueMove(1); return; }
  if (S.queue && e.key === "ArrowLeft") { e.preventDefault(); queueMove(-1); return; }
  if (e.key === "c" && $("#commentBody")) { e.preventDefault(); $("#commentBody").scrollIntoView({ block: "center" }); $("#commentBody").focus(); return; }
  const sel = { a: '[data-decide="approved"][data-rank="1"]', r: '[data-decide="rejected"][data-rank="1"]', e: '[data-decide="needs_research"][data-rank="1"]', n: '[data-decide="no_source"]', o: "[data-pick-source]" }[e.key];
  const b = sel && $("#findOut").querySelector(sel);
  if (b) { e.preventDefault(); b.click(); }
});
$("#decisionDlg").addEventListener("keydown", e => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); $("#dlgOk").click(); } });

/* manual source choice */
let srcPick = null, srcTarget = null, srcAfter = null;
function pickSource(target, after) {
  srcTarget = target; srcAfter = after; srcPick = null;
  $("#srcPair").textContent = `Target: ${tableName(target.table)}${target.column ? "." + target.column : ""}`;
  $("#srcSearch").value = ""; $("#srcOk").disabled = true;
  $("#srcPicked").textContent = "Type at least two letters, then pick a column.";
  $("#sourceDlg").showModal(); $("#srcSearch").focus();
}
typeahead($("#srcSearch"), q => q.trim().length > 1 ? api(P(`/sources?q=${encodeURIComponent(q)}`)) : Promise.resolve([]), item => {
  srcPick = item; $("#srcOk").disabled = false;
  $("#srcPicked").innerHTML = `<b class="mono">${esc(item.value)}</b>${item.label ? ` · ${esc(item.label)}` : ""}${item.detail ? ` · ${esc(item.detail)}` : ""}${item.description ? `<br>${esc(item.description)}` : ""}`;
});
$("#sourceDlg").addEventListener("close", () => {
  if ($("#sourceDlg").returnValue !== "ok" || !srcPick) return;
  openDecision({ decision: "approved", target: srcTarget, source: { table: srcPick.table_id, column: srcPick.column }, after: srcAfter });
});

/* ---------------- progress and decision history ---------------- */
async function loadReviews() {
  if (!S.project?.ready) { $("#progressOut").innerHTML = `<div class="empty">Finish project setup first.</div>`; $("#reviewOut").innerHTML = ""; $("#tableProgress").innerHTML = ""; return; }
  $("#importCard").classList.toggle("hide", !can("reviewer"));
  $("#approvedCsv").href = P("/approved.csv"); $("#approvedXlsx").href = P("/approved.xlsx");
  $("#dbtZip").onclick = ev => { ev.preventDefault(); downloadDbt(P("/dbt.zip")); };
  const [tables, rows, stale, assigned] = await Promise.all([api(P("/progress")), api(P("/feedback")), api(P("/stale")).catch(() => []), api(P("/assigned")).catch(() => [])]);
  S.stale = stale; renderStale();
  S.assigned = assigned; if (S.assignedMine === undefined) S.assignedMine = !!me(); renderAssigned();
  const sum = k => tables.reduce((n, t) => n + t[k], 0);
  const total = sum("columns");
  $("#decisionKpis").innerHTML = [["Target fields", total], ["Mapped", sum("mapped")], ["No source", sum("no_source")], ["Needs research", sum("needs_research")], ["To do", sum("todo")]].map(([k, v]) => `<div class="kpi"><b>${v}</b>${k}</div>`).join("")
    + `<div class="kpi"><b>${total ? Math.round(100 * sum("done") / total) : 0}%</b>Done</div>`
    + (stale.length ? `<div class="kpi warnkpi"><b>${stale.length}</b>To recheck</div>` : "");
  $("#progressOut").innerHTML = `<table class="grid"><thead><tr><th>Target table</th><th class="num">Fields</th><th style="min-width:160px">Done</th><th class="num">Mapped</th><th class="num">No source</th><th class="num">Research</th><th class="num">To do</th><th>Sign-off</th><th></th></tr></thead><tbody>${tables.map(t => `<tr>
    <td class="mono">${esc(t.table)}${t.logical_name ? `<div class="muted small plain">${esc(t.logical_name)}</div>` : ""}</td><td class="num">${t.columns}</td>
    <td><div class="bar" style="margin:4px 0"><span style="width:${t.columns ? 100 * t.done / t.columns : 0}%"></span></div><span class="small muted">${t.done} of ${t.columns}</span></td>
    <td class="num">${t.mapped}</td><td class="num">${t.no_source}</td><td class="num">${t.needs_research}</td><td class="num">${t.todo}</td>
    <td>${signoffPill(t.signoff)}</td>
    <td><button class="sm" data-progress="${esc(t.table)}">Review</button></td></tr>`).join("")}</tbody></table>`;
  $("#reviewOut").innerHTML = rows.length ? `<table class="grid"><thead><tr><th>When</th><th>Target</th><th>Source</th><th>Decision</th><th>Load rule</th><th>By</th><th>Note</th></tr></thead><tbody>${rows.map(r => `<tr><td class="muted">${esc(r.created_at.slice(0, 16).replace("T", " "))}</td><td class="mono">${esc(tableName(r.target_table))}${r.target_column ? "." + esc(r.target_column) : ""}</td><td class="mono">${r.source_table ? esc(tableName(r.source_table)) + (r.source_column ? "." + esc(r.source_column) : "") : "—"}${r.extra_sources ? `<div class="muted small">+ ${esc(r.extra_sources.split("|").join(", "))}</div>` : ""}</td><td>${r.decision === "rejected" ? `<span class="pill" style="color:var(--research);background:var(--research-bg)">Rejected</span>` : statusPill({ approved: "mapped" }[r.decision] || r.decision)}</td><td class="small"><code>${esc(r.transformation || "")}</code></td><td>${esc(r.reviewer)}</td><td class="muted">${esc(r.note)}</td></tr>`).join("")}</tbody></table>` : `<div class="empty">No decisions yet.</div>`;
  if (S.progressTable) showTableProgress(S.progressTable);
}
function renderAssigned() {
  const all = S.assigned || [], who = me().toLowerCase(), mineOnly = S.assignedMine && who;
  const mine = all.filter(a => a.assignee.toLowerCase() === who), rows = mineOnly ? mine : all;
  $("#assignedCard").innerHTML = `<div class="row" style="margin-bottom:6px"><h2 style="margin:0">Assigned fields</h2>
    <div class="seg" role="group" aria-label="Whose fields">${who ? `<button class="sm" data-assigned-mine="1" aria-pressed="${!!mineOnly}">Mine (${mine.length})</button>` : ""}<button class="sm" data-assigned-mine="0" aria-pressed="${!mineOnly}">Everyone (${all.length})</button></div>
    <span class="spacer"></span>${rows.length && can("reviewer") ? `<button class="sm primary" data-assigned-queue>Review these one by one</button>` : ""}</div>
    ${rows.length ? `<div class="scroll"><table class="grid"><thead><tr><th>Target</th><th>Assigned to</th><th>Status</th><th>Latest comment</th><th></th></tr></thead><tbody>${rows.map(a => `<tr>
      <td class="mono">${esc(a.target_table)}${a.target_column ? "." + esc(a.target_column) : ""}</td><td>${esc(a.assignee)}<div class="muted small">by ${esc(a.assigned_by)}, ${esc(a.assigned_at.slice(0, 10))}</div></td>
      <td>${statusPill(a.status)}</td><td class="small" style="max-width:340px">${a.last_comment ? `<b>${esc(a.last_comment.author)}:</b> ${esc(a.last_comment.body)}<div class="muted">${plural(a.comments, "comment")}</div>` : `<span class="muted">None</span>`}</td>
      <td><button class="sm" data-open-t="${esc(a.target_table)}" data-open-c="${esc(a.target_column)}">Open</button></td></tr>`).join("")}</tbody></table></div>`
      : `<p class="muted small" style="margin:0">Nothing open is assigned${mineOnly ? " to you" : ""}. Assign a field from its Discussion panel on Find a source, for example a field that needs research.</p>`}`;
}
$("#assignedCard").addEventListener("click", e => {
  const m = e.target.closest("[data-assigned-mine]"); if (m) { S.assignedMine = m.dataset.assignedMine === "1"; renderAssigned(); return; }
  if (e.target.closest("[data-assigned-queue]")) {
    const who = me().toLowerCase(), rows = (S.assigned || []).filter(a => !(S.assignedMine && who) || a.assignee.toLowerCase() === who);
    startQueue(S.assignedMine && who ? "your assigned fields" : "assigned fields", rows.map(a => ({ table: a.target_table, column: a.target_column }))); return;
  }
  openField(e);
});
function renderStale() {
  const st = S.stale || [], card = $("#staleCard");
  card.classList.toggle("hide", !st.length); if (!st.length) { card.innerHTML = ""; return; }
  card.innerHTML = `<div class="row" style="margin-bottom:6px"><h2 style="margin:0">Decisions to recheck</h2><span class="spacer"></span>${can("reviewer") ? `<button class="sm primary" data-stale-queue>Review these one by one</button>` : ""}</div>
    <p class="muted small" style="margin-top:0">The metadata changed after these decisions were recorded: a column was dropped or renamed, or a data type changed. Open each one and confirm or change it; a new decision clears the warning.</p>
    <div class="scroll"><table class="grid"><thead><tr><th>Target</th><th>Decision</th><th>Source</th><th>What changed</th><th></th></tr></thead><tbody>${st.map(x => `<tr>
      <td class="mono">${esc(x.target_table)}${x.target_column ? "." + esc(x.target_column) : ""}</td><td>${statusPill(x.status)}<div class="muted small">${esc(x.reviewer)}${x.decided_at ? ", " + esc(x.decided_at.slice(0, 10)) : ""}</div></td>
      <td class="mono">${esc(x.source || "—")}</td><td>${problemList(x.problems)}</td>
      <td><button class="sm" data-open-t="${esc(x.target_table)}" data-open-c="${esc(x.target_column)}">Open</button></td></tr>`).join("")}</tbody></table></div>`;
}
$("#staleCard").addEventListener("click", e => {
  if (e.target.closest("[data-stale-queue]")) { startQueue("decisions to recheck", S.stale.map(x => ({ table: x.target_table, column: x.target_column }))); return; }
  openField(e);
});
async function showTableProgress(name) {
  S.progressTable = name;
  const q = `?table=${encodeURIComponent(name)}`;
  let r, rules, signed, checked; try { [r, rules, signed, checked] = await Promise.all([api(P(`/progress${q}`)), api(P(`/table-rules${q}`)).catch(() => null), api(P(`/signoffs${q}`)).catch(() => null), api(P(`/checks${q}`)).catch(() => null)]); } catch (err) { $("#tableProgress").innerHTML = ""; S.progressTable = null; return; }
  const reviewer = can("reviewer"), open = queueFields(r.columns, r.table.name).length;
  S.progressDetail = r; S.rulesInfo = rules; S.signoff = signed; S.checks = checked;
  $("#tableProgress").innerHTML = `<div class="card"><div class="row" style="margin-bottom:8px"><h2 style="margin:0" class="mono">${esc(r.table.name)}</h2><span class="spacer"></span>
    ${reviewer && open ? `<button class="sm primary" data-queue-table>Review ${plural(open, "open field")} one by one</button><button class="sm" data-map-table="${esc(r.table.name)}">Review in bulk</button>` : ""}<span class="muted small">Mapping sheet:</span><a class="btn sm" href="${P(`/map-table.xlsx?table=${encodeURIComponent(r.table.id)}`)}">Excel</a><a class="btn sm" href="${P(`/map-table.csv?table=${encodeURIComponent(r.table.id)}`)}">CSV</a><button class="sm ghost" data-close-progress>Close</button></div>
    ${rules ? `<div id="rulesBox">${rulesHtml(rules)}</div>` : ""}${signed ? `<div id="signoffBox">${signoffHtml(signed)}</div>` : ""}${checked ? `<div id="checksBox">${checksHtml(checked)}</div>` : ""}
    <div class="scroll"><table class="grid"><thead><tr><th>Target column</th><th>Status</th><th>Source</th><th>How</th><th>Load rule</th><th>By</th><th></th></tr></thead><tbody>${r.columns.map(c => `<tr>
      <td class="mono"><b>${esc(c.column)}</b><div class="muted small plain">${esc([c.logical_name, c.data_type].filter(Boolean).join(" · "))}</div><div class="plain">${profileLine(c.profile)}</div>${c.quality ? `<div class="small plain">Rules: ${esc(c.quality)}</div>` : ""}${checkLine(c.checks)}</td>
      <td>${statusPill(c.status)}${problemList(c.problems)}${c.assignee ? `<div class="small muted">Assigned to ${esc(c.assignee)}</div>` : ""}${c.comments ? `<div class="small muted">${plural(c.comments, "comment")}</div>` : ""}</td><td class="mono">${esc(c.source || "—")}${c.extra_sources.length ? `<div class="muted small">+ ${esc(c.extra_sources.join(", "))}</div>` : ""}</td>
      <td class="small">${esc((c.mapping_type || "").replace("_", " "))}${c.value_map ? `<div class="muted">Values: ${esc(c.value_map)}</div>` : ""}</td><td class="small" style="max-width:280px"><code>${esc(c.transformation)}</code>${c.note ? `<div class="muted">${esc(c.note)}</div>` : ""}</td>
      <td class="small muted">${esc(c.reviewer)}${c.decided_at ? `<br>${esc(c.decided_at.slice(0, 10))}` : ""}</td>
      <td style="white-space:nowrap"><button class="sm" data-open-t="${esc(r.table.name)}" data-open-c="${esc(c.column)}">Open</button>${c.status === "mapped" && (c.value_map || reviewer) ? ` <button class="sm" data-values-t="${esc(r.table.id)}" data-values-c="${esc(c.column)}">Values</button>` : ""}${c.quality || reviewer ? ` <button class="sm" data-quality-t="${esc(r.table.id)}" data-quality-c="${esc(c.column)}">Rules</button>` : ""}</td></tr>`).join("")}</tbody></table></div></div>`;
}
$("#progressOut").addEventListener("click", e => { const b = e.target.closest("[data-progress]"); if (b) { showTableProgress(b.dataset.progress).then(() => $("#tableProgress").scrollIntoView({ behavior: "smooth" })); } });
$("#tableProgress").addEventListener("submit", async e => {
  if (e.target.id !== "signoffForm") return;
  e.preventDefault();
  const by = S.config.user || $("#signoffWho")?.value.trim() || "";
  if (!S.config.user && by) store.set("reviewer", by);
  try {
    S.signoff = await api(P("/signoffs"), { method: "POST", body: JSON.stringify({ target_table: S.signoff.table.id, note: $("#signoffNote").value, by }) });
    $("#signoffBox").innerHTML = signoffHtml(S.signoff); toast(`Signed off as version ${S.signoff.state.version}.`); loadReviews();
  } catch (err) { toast(err.message); }
});
$("#tableProgress").addEventListener("click", e => {
  if (e.target.closest("[data-close-progress]")) { S.progressTable = null; $("#tableProgress").innerHTML = ""; return; }
  if (e.target.closest("[data-queue-table]")) { const r = S.progressDetail; startQueue(r.table.name, queueFields(r.columns, r.table.name)); return; }
  if (e.target.closest("[data-edit-rules]")) { openRules(); return; }
  const vb = e.target.closest("[data-values-t]"); if (vb) { openValues(vb.dataset.valuesT, vb.dataset.valuesC); return; }
  const qb = e.target.closest("[data-quality-t]"); if (qb) { openQuality(qb.dataset.qualityT, qb.dataset.qualityC); return; }
  if (e.target.closest("[data-queue-changed]")) { const s = S.signoff; startQueue(`${tableName(s.table.id)}: changed since version ${s.state.version}`, s.state.changed_fields.map(column => ({ table: s.table.name, column }))); return; }
  const cmp = e.target.closest("[data-compare]"); if (cmp) { showComparison(+cmp.dataset.compare); return; }
  if (e.target.closest("[data-load-sql]")) { showLoadSql(); return; }
  const rc = e.target.closest("[data-run-checks]"); if (rc) { runChecks(rc); return; }
  if (e.target.closest("[data-dbt]")) { downloadDbt(P(`/dbt.zip?table=${encodeURIComponent(S.rulesInfo.table.id)}`)); return; }
  const m = e.target.closest("[data-map-table]"); if (m) { $("#mapTable").value = m.dataset.mapTable; location.hash = "#bulk"; $("#mapBtn").click(); return; }
  openField(e);
});
/* ---------------- value mappings ---------------- */
function addValueRow(entry = {}) {
  const ro = can("reviewer") ? "" : " readonly";
  $("#valuesRows").insertAdjacentHTML("beforeend", `<div class="vrow"><input data-v="source" class="mono" maxlength="200" aria-label="Source value" value="${esc(entry.source || "")}"${ro}><input data-v="target" maxlength="200" aria-label="Target value" value="${esc(entry.target || "")}"${ro}>${ro ? "<span></span>" : `<button type="button" class="sm ghost" data-v-remove>Remove</button>`}</div>`);
}
const valueEntries = () => [...$("#valuesRows").children].map(row => ({ source: row.querySelector('[data-v="source"]').value.trim(), target: row.querySelector('[data-v="target"]').value.trim() })).filter(x => x.source || x.target);
function renderValues(v) {
  S.values = v;
  const vm = v.value_map, reviewer = can("reviewer"), f = v.field;
  $("#valuesFor").textContent = `${tableName(f.table_id)}.${f.column}`;
  $("#valuesAbout").textContent = (v.source ? `Translates ${v.source.table.split(".").pop()}.${v.source.column}${v.source.data_type ? ` (${v.source.data_type})` : ""} into ${f.column}${f.data_type ? ` (${f.data_type})` : ""}.` : `${f.column} isn't mapped to a source yet; Draft SQL uses this mapping once it is.`)
    + ` Draft SQL writes it as a CASE expression and adds a check for source values the list doesn't cover.${vm ? ` Saved by ${vm.author}, ${vm.created_at.slice(0, 10)}${vm.versions > 1 ? `, version ${vm.versions}` : ""}.` : ""}`;
  $("#valuesRows").innerHTML = ""; (vm?.entries || []).forEach(addValueRow); if (!vm && reviewer) addValueRow();
  $("#valuesDefault").value = vm?.default_kind || "null"; $("#valuesDefaultValue").value = vm?.default_value || "";
  $("#valuesDefaultValue").classList.toggle("hide", $("#valuesDefault").value !== "value");
  $("#valuesDefault").disabled = $("#valuesDefaultValue").readOnly = !reviewer;
  $("#valuesSuggest").classList.toggle("hide", !reviewer || !v.suggested.length);
  $("#valuesSuggest").textContent = `Add ${plural(v.suggested.length, "example")} from the profile`;
  $("#valuesCsv").href = P(`/value-map.csv?table=${encodeURIComponent(f.table_id)}&column=${encodeURIComponent(f.column)}`);
  $("#valuesCsv").classList.toggle("hide", !vm);
  for (const id of ["#valuesAdd", "#valuesUpload", "#valuesSave", "#valuesTip"]) $(id).classList.toggle("hide", !reviewer);
  $("#valuesClear").classList.toggle("hide", !reviewer || !vm);
  $("#valuesWhoWrap").classList.toggle("hide", !reviewer || !!S.config.user); $("#valuesWho").value = me();
  $("#valuesMsg").textContent = "";
}
async function openValues(table, column) {
  try {
    renderValues(await api(P(`/value-map?table=${encodeURIComponent(table)}&column=${encodeURIComponent(column)}`)));
    $("#valuesDlg").showModal();
  } catch (err) { toast(err.message); }
}
function valuesSaved(v, message) {
  renderValues(v); toast(message);
  const summary = document.querySelector("#findOut [data-values-summary]");
  if (summary && S.result?.target?.column?.name === v.field.column) { summary.textContent = v.summary || "none"; }
  if (S.progressTable) showTableProgress(S.progressTable);
}
async function saveValues(entries) {
  const author = S.config.user || $("#valuesWho").value.trim();
  if (!S.config.user && author) store.set("reviewer", author);
  const f = S.values.field;
  try {
    const v = await api(P("/value-map"), { method: "PUT", body: JSON.stringify({ target_table: f.table_id, target_column: f.column, entries,
      default_kind: $("#valuesDefault").value, default_value: $("#valuesDefaultValue").value.trim(), author }) });
    valuesSaved(v, entries.length ? `Saved ${plural(entries.length, "value")}.` : "Value mapping removed.");
    if (entries.length) $("#valuesDlg").close();
  } catch (err) { $("#valuesMsg").textContent = err.message; }
}
$("#valuesAdd").addEventListener("click", () => { addValueRow(); $("#valuesRows").lastElementChild.querySelector("input").focus(); });
$("#valuesSuggest").addEventListener("click", () => {
  const empty = [...$("#valuesRows").children].filter(r => ![...r.querySelectorAll("input")].some(i => i.value.trim()));
  empty.forEach(r => r.remove());
  S.values.suggested.forEach(source => addValueRow({ source })); $("#valuesSuggest").classList.add("hide");
});
$("#valuesRows").addEventListener("click", e => { const b = e.target.closest("[data-v-remove]"); if (b) b.closest(".vrow").remove(); });
$("#valuesRows").addEventListener("paste", e => {
  const text = e.clipboardData?.getData("text") || "";
  if (!/[\t\n]/.test(text.trim())) return;
  e.preventDefault();
  const rows = text.replace(/\r/g, "").split("\n").map(line => line.split("\t")).filter(cells => cells.some(c => c.trim()));
  let row = e.target.closest(".vrow");
  rows.forEach((cells, i) => {
    if (i > 0 || !row) { addValueRow(); row = $("#valuesRows").lastElementChild; }
    row.querySelector('[data-v="source"]').value = (cells[0] || "").trim();
    if (cells.length > 1) row.querySelector('[data-v="target"]').value = cells[1].trim();
  });
  toast(`Pasted ${plural(rows.length, "row")}.`);
});
$("#valuesDefault").addEventListener("change", () => { $("#valuesDefaultValue").classList.toggle("hide", $("#valuesDefault").value !== "value"); if ($("#valuesDefault").value === "value") $("#valuesDefaultValue").focus(); });
$("#valuesForm").addEventListener("submit", e => { if (e.submitter?.value === "cancel") return; e.preventDefault(); saveValues(valueEntries()); });
$("#valuesClear").addEventListener("click", () => saveValues([]));
$("#valuesFile").addEventListener("change", async () => {
  const file = $("#valuesFile").files[0]; $("#valuesFile").value = ""; if (!file) return;
  const f = S.values.field, body = new FormData();
  body.append("table", f.table_id); body.append("column", f.column); body.append("author", S.config.user || $("#valuesWho").value.trim());
  body.append("default_kind", $("#valuesDefault").value); body.append("default_value", $("#valuesDefaultValue").value.trim()); body.append("file", file);
  try { const v = await api(P("/value-map/import"), { method: "POST", body }); valuesSaved(v, `Imported ${plural(v.value_map?.entries.length || 0, "value")}.`); }
  catch (err) { $("#valuesMsg").textContent = err.message; }
});

/* ---------------- data quality rules ---------------- */
const QUALITY_HINTS = { INTEGER: "e.g. 0", DECIMAL: "e.g. 0.00", DATE: "YYYY-MM-DD", TIMESTAMP: "YYYY-MM-DD HH:MM:SS", TEXT: "compared as text" };
function typeFamily(t) {  // mirrors text.type_family on the server
  const base = (t || "").toUpperCase().split("(")[0].trim();
  if (!base) return "";
  if (/^(STRING|TEXT|N?VARCHAR|N?CHAR|CHARACTER)$/.test(base)) return "TEXT";
  if (/^((BIG|SMALL|TINY)?INT(EGER)?|LONG|SHORT|BYTE)$/.test(base)) return "INTEGER";
  if (/^(NUMBER|DECIMAL|NUMERIC)$/.test(base)) { const m = t.match(/,\s*(\d+)\s*\)/); return t.includes("(") && (!m || m[1] === "0") ? "INTEGER" : "DECIMAL"; }
  if (/^(FLOAT|DOUBLE|REAL|FLOAT64)$/.test(base)) return "DECIMAL";
  if (base.startsWith("TIMESTAMP") || base === "DATETIME") return "TIMESTAMP";
  if (base === "DATE") return "DATE";
  if (base === "BOOLEAN" || base === "BOOL") return "BOOLEAN";
  return "OTHER";
}
function renderQuality(v) {
  S.quality = v;
  const r = v.rules || {}, f = v.field, reviewer = can("reviewer"), family = typeFamily(f.data_type);
  $("#qualityFor").textContent = `${tableName(f.table_id)}.${f.column}`;
  $("#qualityAbout").textContent = `${f.column}${f.data_type ? ` (${f.data_type})` : ""}. Draft SQL counts the rows in its load output that break each rule, so every count should be 0.${v.rules ? ` Saved by ${v.rules.author}, ${v.rules.created_at.slice(0, 10)}${v.rules.versions > 1 ? `, version ${v.rules.versions}` : ""}.` : ""}`;
  $("#qualityWarn").innerHTML = v.warnings.length ? `<div class="warnbox small">${v.warnings.map(esc).join("<br>")}</div>` : "";
  const label = s => s.rule === "allowed" ? `Allowed values: ${s.value.join(", ")}` : s.rule === "min" ? `Minimum ${s.value}` : s.rule === "max" ? `Maximum ${s.value}` : s.rule[0].toUpperCase() + s.rule.slice(1);
  S.qualityFresh = v.suggested.filter(s => s.rule === "allowed" ? !(r.allowed || []).length : !r[s.rule]);
  $("#qualitySuggest").innerHTML = reviewer && S.qualityFresh.length ? `<div class="infobox small"><b>Suggested</b><ul class="qsuggest">${S.qualityFresh.map((s, i) => `<li>${esc(label(s))} <span class="muted">(${esc(s.reason)})</span> <button type="button" class="linkish" data-q-use="${i}">Use</button></li>`).join("")}</ul></div>` : "";
  $("#qRequired").checked = !!r.required; $("#qUnique").checked = !!r.unique;
  $("#qAllowed").value = (r.allowed || []).join("\n"); $("#qPattern").value = r.pattern || "";
  $("#qMin").value = r.min || ""; $("#qMax").value = r.max || ""; $("#qLength").value = r.max_length || ""; $("#qNote").value = r.note || "";
  $("#qMin").placeholder = $("#qMax").placeholder = QUALITY_HINTS[family] || "";
  $("#qRangeRow").classList.toggle("hide", family === "BOOLEAN" || family === "OTHER");
  $("#qLengthWrap").classList.toggle("hide", family !== "TEXT" && family !== "");
  for (const el of $("#qualityForm").querySelectorAll("input:not(#qualityWho), textarea")) el.disabled = !reviewer;
  $("#qualitySave").classList.toggle("hide", !reviewer); $("#qualityClear").classList.toggle("hide", !reviewer || !v.rules);
  $("#qualityWhoWrap").classList.toggle("hide", !reviewer || !!S.config.user); $("#qualityWho").value = me();
  $("#qualityMsg").textContent = "";
}
async function openQuality(table, column) {
  try {
    renderQuality(await api(P(`/quality-rules?table=${encodeURIComponent(table)}&column=${encodeURIComponent(column)}`)));
    $("#qualityDlg").showModal();
  } catch (err) { toast(err.message); }
}
async function saveQuality(clear) {
  const author = S.config.user || $("#qualityWho").value.trim();
  if (!S.config.user && author) store.set("reviewer", author);
  const f = S.quality.field, length = $("#qLength").value.trim();
  const body = clear ? {} : { required: $("#qRequired").checked, unique: $("#qUnique").checked,
    allowed: $("#qAllowed").value.split("\n").map(x => x.trim()).filter(Boolean), pattern: $("#qPattern").value.trim(),
    min: $("#qMin").value.trim(), max: $("#qMax").value.trim(), max_length: length ? Number(length) : null, note: $("#qNote").value.trim() };
  try {
    const v = await api(P("/quality-rules"), { method: "PUT", body: JSON.stringify({ target_table: f.table_id, target_column: f.column, author, ...body }) });
    renderQuality(v); toast(v.rules ? `Saved: ${v.summary}.` : "Rules removed.");
    const summary = document.querySelector("#findOut [data-quality-summary]");
    if (summary && S.result?.target?.column?.name === f.column) summary.textContent = v.summary || "none";
    if (S.progressTable) showTableProgress(S.progressTable);
    if (v.rules && !v.warnings.length) $("#qualityDlg").close();
  } catch (err) { $("#qualityMsg").textContent = err.message; }
}
$("#qualitySuggest").addEventListener("click", e => {
  const b = e.target.closest("[data-q-use]"); if (!b) return;
  const s = S.qualityFresh[Number(b.dataset.qUse)];
  if (s.rule === "required") $("#qRequired").checked = true;
  else if (s.rule === "unique") $("#qUnique").checked = true;
  else if (s.rule === "allowed") $("#qAllowed").value = s.value.join("\n");
  else $(s.rule === "min" ? "#qMin" : "#qMax").value = s.value;
  b.closest("li").remove();
  if (!document.querySelector("#qualitySuggest li")) $("#qualitySuggest").innerHTML = "";
});
$("#qualityForm").addEventListener("submit", e => { if (e.submitter?.value === "cancel") return; e.preventDefault(); saveQuality(false); });
$("#qualityClear").addEventListener("click", () => saveQuality(true));

/* ---------------- sign-off ---------------- */
function signoffPill(s) {
  if (!s?.version) return `<span class="muted small">—</span>`;
  return s.changed ? `<span class="pill" style="color:var(--research);background:var(--research-bg)">Changed since v${s.version}</span>`
    : `<span class="pill" style="color:var(--use);background:var(--use-bg)">Signed off v${s.version}</span>`;
}
function signoffHtml(s) {
  const st = s.state, ready = s.readiness, next = st.version + 1, xlsxUrl = v => P(`/signoffs/${v}.xlsx?table=${encodeURIComponent(s.table.id)}`);
  const status = !st.version ? `<p class="muted small" style="margin:4px 0 0">Not signed off yet. Signing off freezes this table's mapping and rules as version 1, so everyone can see what was agreed and what changed after.</p>`
    : st.changed ? `<div class="warnbox" style="margin-top:8px"><b>Changed since version ${st.version}</b> <span class="muted">(signed off by ${esc(st.signed_by)}, ${esc(st.signed_at.slice(0, 10))})</span>
        <ul class="problems small">${st.changes.slice(0, 20).map(c => `<li>${esc(c)}</li>`).join("")}${st.changes.length > 20 ? `<li>…and ${st.changes.length - 20} more</li>` : ""}</ul>
        <div class="row" style="margin-top:6px">${st.changed_fields.length && can("reviewer") ? `<button class="sm" data-queue-changed>Review ${plural(st.changed_fields.length, "changed field")} one by one</button>` : ""}<button class="sm" data-compare="${st.version}">Compare with version ${st.version}</button></div></div>`
    : `<p class="small" style="margin:4px 0 0">${signoffPill(st)} <span class="muted">by ${esc(st.signed_by)}, ${esc(st.signed_at.slice(0, 10))}. Nothing has changed since.</span>${st.note ? `<span class="cbody muted"> “${esc(st.note)}”</span>` : ""}</p>`;
  const blockers = [ready.open.length ? `${plural(ready.open.length, "field")} still open` : "", ready.stale.length ? `${plural(ready.stale.length, "decision")} to recheck` : ""].filter(Boolean).join(" and ");
  const form = !s.can_sign || (st.version && !st.changed) ? "" : ready.ready
    ? `<form id="signoffForm" class="row" style="margin-top:10px">${S.config.user ? "" : `<label for="signoffWho" class="hide">Your name</label><input id="signoffWho" maxlength="120" style="max-width:180px" placeholder="Your name" value="${esc(me())}" required>`}
        <label for="signoffNote" class="hide">Note</label><input id="signoffNote" maxlength="1000" style="flex:1;min-width:200px" placeholder="Note, such as where it was agreed (optional)"><button class="sm primary">Sign off as version ${next}</button></form>`
    : `<p class="muted small" style="margin:8px 0 0">To sign off, settle every field first: ${esc(blockers)}.</p>`;
  const history = s.versions.length ? `<details class="more" style="margin-top:8px"><summary>${plural(s.versions.length, "signed-off version")}</summary><ul class="versions">${s.versions.map(v => `<li><div><b>v${v.version}</b> ${esc(v.signed_by)} <span class="muted">· ${esc(v.created_at.slice(0, 16).replace("T", " "))}</span>${v.note ? `<div class="muted cbody">${esc(v.note)}</div>` : ""}</div>
      <span class="row"><a class="btn sm" href="${xlsxUrl(v.version)}">Excel</a><button class="sm" data-compare="${v.version}">Changes since</button></span></li>`).join("")}</ul></details>` : "";
  return `<div class="rules"><div class="row"><h3 style="margin:0">Sign-off</h3></div>${status}${form}${history}<div id="compareOut"></div></div>`;
}
async function showComparison(version) {
  try {
    const d = await api(P(`/signoffs/compare?table=${encodeURIComponent(S.signoff.table.id)}&version=${version}`));
    const items = d.fields.map(f => f.text).concat(d.rules_changed ? ["The table rules changed."] : []);
    $("#compareOut").innerHTML = `<div class="recorded" style="margin:10px 0 0"><b>Changes since version ${d.version}</b>${items.length ? `<ul class="list small">${items.map(x => `<li>${esc(x)}</li>`).join("")}</ul>` : `<p class="muted small" style="margin:4px 0 0">None: the mapping matches version ${d.version}.</p>`}</div>`;
  } catch (err) { toast(err.message); }
}

/* ---------------- data checks ---------------- */
const checkPill = run => run.passed ? `<span class="pill" style="color:var(--use);background:var(--use-bg)">All rules pass</span>`
  : `<span class="pill" style="color:var(--warn);background:var(--low-bg)">${plural(run.failed, "rule")} broken</span>`;
function checkLine(results) {
  if (!results?.length) return "";
  const bad = results.filter(x => x.failing);
  return `<div class="small plain">Last check: ${bad.length ? `<span class="err">${bad.map(x => `${esc(x.label.toLowerCase())} in ${Number(x.failing).toLocaleString()} rows`).join("; ")}</span>` : `<span style="color:var(--use)">passes</span>`}</div>`;
}
function checksHtml(c) {
  const run = c.latest, n = v => Number(v).toLocaleString(), share = f => run.rows ? ` <span class="muted">(${(100 * f / run.rows).toFixed(f * 1000 < run.rows ? 2 : 1)}%)</span>` : "";
  const button = c.can_run ? `<button class="sm${run ? "" : " primary"}" data-run-checks>${run ? "Run again" : "Run checks"}</button>` : "";
  const about = `<p class="muted small" style="margin:4px 0 0">Runs this table's data quality rules${c.sql && /COUNT\(DISTINCT/.test(c.sql) ? " and key" : ""} against the loaded table in Databricks. Only counts come back; no rows leave the warehouse.</p>`;
  if (!run) return `<div class="rules"><div class="row"><h3 style="margin:0">Data checks</h3><span class="spacer"></span>${button}</div>${about}${c.reason ? `<p class="small" style="margin:6px 0 0">${esc(c.reason)}</p>` : ""}${querySql(c.sql)}</div>`;
  const bad = run.results.filter(x => x.failing), good = run.results.filter(x => !x.failing);
  const row = x => `<tr><td class="mono">${esc(x.column || (x.key || []).join(", "))}</td><td>${esc(x.label)}</td><td style="text-align:right">${n(x.failing)}${x.failing ? share(x.failing) : ""}</td></tr>`;
  return `<div class="rules"><div class="row"><h3 style="margin:0">Data checks</h3><span class="spacer"></span>${button}</div>
    <p class="small" style="margin:6px 0 0">${checkPill(run)} <span class="muted">${n(run.rows)} rows checked by ${esc(run.run_by)}, ${esc(run.created_at.slice(0, 16).replace("T", " "))}.</span></p>
    ${c.stale ? `<div class="warnbox" style="margin-top:8px">The rules or key changed since this run, so these results may be out of date.${c.can_run ? " Run the checks again." : ""}</div>` : ""}
    ${c.reason && !c.can_run && c.enabled ? `<p class="small" style="margin:6px 0 0">${esc(c.reason)}</p>` : ""}
    ${bad.length ? `<table class="grid small" style="margin-top:8px"><thead><tr><th>Field</th><th>Broken rule</th><th style="text-align:right">Rows</th></tr></thead><tbody>${bad.map(row).join("")}</tbody></table>` : ""}
    ${good.length ? `<details class="more small" style="margin-top:8px"${bad.length ? "" : " open"}><summary>${plural(good.length, "rule")} ${good.length === 1 ? "passes" : "pass"}</summary><table class="grid small"><tbody>${good.map(row).join("")}</tbody></table></details>` : ""}
    ${querySql(c.sql)}
    ${c.history.length > 1 ? `<details class="more small" style="margin-top:6px"><summary>Earlier runs</summary><ul class="list">${c.history.slice(1).map(h => `<li>${esc(h.created_at.slice(0, 16).replace("T", " "))} · ${esc(h.run_by)} · ${n(h.rows)} rows · ${h.failed ? `<span class="err">${plural(h.failed, "rule")} broken</span>` : "all pass"}</li>`).join("")}</ul></details>` : ""}</div>`;
}
const querySql = sql => sql ? `<details class="more small" style="margin-top:6px"><summary>The query it runs</summary><pre class="mono" style="white-space:pre-wrap;margin:6px 0 0">${esc(sql)}</pre></details>` : "";
async function runChecks(button) {
  button.disabled = true; button.textContent = "Running…";
  try {
    const c = await api(P("/checks"), { method: "POST", body: JSON.stringify({ target_table: S.checks.table.id }) });
    toast(c.latest.passed ? "Every rule passes." : `${plural(c.latest.failed, "rule")} broken.`);
    await showTableProgress(S.progressTable);
    $("#checksBox")?.scrollIntoView({ block: "nearest" });
  } catch (err) { toast(err.message); button.disabled = false; button.textContent = "Run checks"; }
}

/* ---------------- table rules and draft SQL ---------------- */
function rulesHtml(t) {
  const r = t.rules, reviewer = can("reviewer");
  const body = r ? `<dl><dt>From</dt><dd class="mono">${esc(r.driving_table)} AS ${esc(r.driving_alias)}</dd>
      ${r.joins.map(j => `<dt>${esc(j.type[0].toUpperCase() + j.type.slice(1))} join</dt><dd class="mono">${esc(j.table)} AS ${esc(j.alias)} ON ${esc(j.on)}</dd>`).join("")}
      ${r.filters ? `<dt>Filters</dt><dd class="mono">${esc(r.filters)}</dd>` : ""}
      ${r.key_columns.length ? `<dt>Key</dt><dd><span class="mono">${esc(r.key_columns.join(", "))}</span>${r.dedup_order ? ` <span class="muted">· when a key repeats, keep the first by</span> <span class="mono">${esc(r.dedup_order)}</span>` : ""}</dd>` : ""}
      ${r.grain ? `<dt>One row per</dt><dd>${esc(r.grain)}</dd>` : ""}${r.notes ? `<dt>Notes</dt><dd class="cbody">${esc(r.notes)}</dd>` : ""}</dl>
      <div class="muted small" style="margin-top:6px">Saved by ${esc(t.saved_by)}, ${esc(t.saved_at.slice(0, 10))}${t.versions > 1 ? ` · version ${t.versions}` : ""}</div>
      ${t.warnings.length ? `<ul class="problems small">${t.warnings.map(w => `<li>${esc(w)}</li>`).join("")}</ul>` : ""}`
    : `<p class="muted small" style="margin:4px 0 0">Not set yet. Say which source table drives this table, how the others join, and which columns identify one row, so the S2T sheet is complete and the draft SQL runs.${t.suggested ? ` From the approved mappings, a likely start is <span class="mono">${esc(t.suggested.driving_table)}</span>${t.suggested.joins.length ? `, joined to <span class="mono">${esc(t.suggested.joins.map(j => j.table).join(", "))}</span>` : ""}.` : ""}</p>`;
  return `<div class="rules"><div class="row"><h3 style="margin:0">Table rules</h3><span class="spacer"></span>${reviewer ? `<button class="sm" data-edit-rules>${r ? "Edit rules" : "Set rules"}</button>` : ""}<button class="sm" data-load-sql>Draft SQL</button><button class="sm" data-dbt title="This table as a dbt model with its sources and tests">dbt model</button></div>${body}</div>`;
}
const suggestSources = q => api(P(`/suggest?side=source&q=${encodeURIComponent(q)}`));
function addJoin(j = {}) {
  const types = S.rulesInfo?.join_types || ["inner", "left", "full"], kind = j.type || "left";
  $("#rJoins").insertAdjacentHTML("beforeend", `<div class="join"><select data-j="type" aria-label="Join type">${types.map(x => `<option value="${x}"${x === kind ? " selected" : ""}>${x.toUpperCase()}</option>`).join("")}</select>
    <div class="ta"><input data-j="table" aria-label="Joined table" placeholder="Source table" value="${esc(j.table || "")}" role="combobox" aria-expanded="false" autocomplete="off"></div>
    <input data-j="alias" aria-label="Alias" class="mono" placeholder="Alias" maxlength="64" value="${esc(j.alias || "")}">
    <input data-j="on" aria-label="Join condition" class="mono" placeholder="A.ID = B.ID" maxlength="1000" value="${esc(j.on || "")}">
    <button type="button" class="sm ghost" data-j-remove>Remove</button></div>`);
  typeahead($("#rJoins").lastElementChild.querySelector('[data-j="table"]'), suggestSources);
}
function openRules() {
  const t = S.rulesInfo, r = t.rules || t.suggested || { driving_table: "", driving_alias: "", joins: [], filters: "", key_columns: [], dedup_order: "", grain: "", notes: "" };
  $("#rulesFor").textContent = t.table.name;
  $("#rDriving").value = r.driving_table; $("#rDrivingAlias").value = r.driving_alias || "";
  $("#rJoins").innerHTML = ""; r.joins.forEach(j => addJoin(j));
  $("#rFilters").value = r.filters; $("#rKeys").value = r.key_columns.join(", "); $("#rDedup").value = r.dedup_order;
  $("#rGrain").value = r.grain; $("#rNotes").value = r.notes;
  const cols = (S.progressDetail?.columns || []).map(c => c.column);
  $("#rKeysHint").textContent = cols.length ? `Columns: ${cols.slice(0, 12).join(", ")}${cols.length > 12 ? "…" : ""}` : "";
  $("#rWhoWrap").classList.toggle("hide", !!S.config.user); $("#rWho").value = me(); $("#rWho").required = !S.config.user;
  $("#rulesMsg").textContent = ""; $("#rulesDlg").showModal();
  const emptyOn = [...document.querySelectorAll('#rJoins [data-j="on"]')].find(x => !x.value);
  (emptyOn || (r.driving_table ? $("#rFilters") : $("#rDriving"))).focus();
}
typeahead($("#rDriving"), suggestSources);
$("#rAddJoin").addEventListener("click", () => { addJoin(); $("#rJoins").lastElementChild.querySelector('[data-j="table"]').focus(); });
$("#rJoins").addEventListener("click", e => { const b = e.target.closest("[data-j-remove]"); if (b) b.closest(".join").remove(); });
$("#rulesForm").addEventListener("submit", async e => {
  if (e.submitter?.value === "cancel") return;
  e.preventDefault();
  const joins = [...$("#rJoins").children].map(row => Object.fromEntries([...row.querySelectorAll("[data-j]")].map(x => [x.dataset.j, x.value.trim()])));
  const author = S.config.user || $("#rWho").value.trim();
  const body = { target_table: S.rulesInfo.table.id, driving_table: $("#rDriving").value.trim(), driving_alias: $("#rDrivingAlias").value.trim(), joins,
    filters: $("#rFilters").value, key_columns: $("#rKeys").value.split(",").map(s => s.trim()).filter(Boolean), dedup_order: $("#rDedup").value,
    grain: $("#rGrain").value, notes: $("#rNotes").value, author };
  if (!S.config.user && author) store.set("reviewer", author);
  try {
    S.rulesInfo = await api(P("/table-rules"), { method: "PUT", body: JSON.stringify(body) });
    $("#rulesDlg").close(); $("#rulesBox").innerHTML = rulesHtml(S.rulesInfo); toast("Table rules saved.");
  } catch (err) { $("#rulesMsg").textContent = err.message; }
});
async function showSql(url, title, about, download) {
  const res = await fetch(url, { headers: { "X-Schema-Compass": "1" } });
  if (!res.ok) { let m = res.statusText; try { m = (await res.json()).detail || m; } catch {} throw new Error(m); }
  $("#sqlTitle").textContent = title; $("#sqlFor").textContent = about; $("#sqlText").value = await res.text();
  $("#sqlDownload").classList.toggle("hide", !download); if (download) $("#sqlDownload").href = download;
  $("#sqlDlg").showModal(); $("#sqlText").scrollTop = 0;
}
async function downloadDbt(url) {
  try {
    const res = await fetch(url, { headers: { "X-Schema-Compass": "1" } });
    if (!res.ok) { let m = res.statusText; try { m = (await res.json()).detail || m; } catch {} throw new Error(m); }
    const name = (res.headers.get("Content-Disposition") || "").match(/filename="([^"]+)"/)?.[1] || "dbt.zip";
    const a = document.createElement("a"); a.href = URL.createObjectURL(await res.blob()); a.download = name; a.click();
    const left = +res.headers.get("X-Left-Out") || 0;
    toast(`Downloaded a dbt project with ${plural(+res.headers.get("X-Models") || 0, "model")}.${left ? ` ${plural(left, "table")} with nothing approved yet ${left === 1 ? "is" : "are"} listed in its README.` : ""} Search it for TODO before running.`);
  } catch (err) { toast(err.message); }
}
async function showLoadSql() {
  const t = S.rulesInfo.table, q = `?table=${encodeURIComponent(t.id)}`;
  try {
    await showSql(P(`/load-sql${q}`), "Draft load query", `Builds ${t.name} from the approved mappings and the table rules, then checks row counts${S.rulesInfo.rules?.key_columns.length ? " and repeated keys" : ""}. Schema Compass doesn't run it: fix every line marked TODO, then run it where you have access.`, P(`/load-sql${q}&download=true`));
  } catch (err) { toast(err.message); }
}

function openField(e) {
  const b = e.target.closest("[data-open-t]"); if (!b) return false;
  $("#tTable").value = b.dataset.openT; $("#tColumn").value = b.dataset.openC; location.hash = "#find"; $("#findForm").requestSubmit(); return true;
}
async function importReview(file) {
  if (!file) return;
  $("#importMsg").textContent = `Reading ${file.name}…`;
  const fd = new FormData(); fd.append("file", file);
  try {
    const r = await api(P("/decisions/import"), { method: "POST", body: fd });
    $("#importMsg").innerHTML = `Saved ${plural(r.saved, "decision")}; skipped ${plural(r.skipped, "row")} with no status or no change.`
      + (r.error_count ? `<div class="warnbox">${plural(r.error_count, "row")} not imported: ${r.errors.slice(0, 8).map(x => esc(`row ${x.row}: ${x.error}`)).join("; ")}${r.error_count > 8 ? "…" : ""}</div>` : "");
    loadReviews();
  } catch (err) { $("#importMsg").innerHTML = `<span class="err">${esc(err.message)}</span>`; }
}
$("#importFile").addEventListener("change", e => importReview(e.target.files[0]));

/* ---------------- source browser ---------------- */
async function loadSources() {
  if (!S.project?.ready) { $("#srcTables").innerHTML = `<div class="empty">Finish project setup first.</div>`; $("#srcDetail").innerHTML = ""; return; }
  $("#usageCsv").href = P("/source-usage.csv");
  try { S.srcTables = await api(P("/source-usage")); } catch (err) { $("#srcTables").innerHTML = `<div class="err">${esc(err.message)}</div>`; return; }
  renderSrcTables();
  if (S.srcTable) showSourceTable(S.srcTable);
}
function renderSrcTables() {
  const q = $("#srcFilter").value.trim().toLowerCase(), unusedOnly = $("#srcUnusedOnly").checked;
  const rows = (S.srcTables || []).filter(t => (!q || t.table.toLowerCase().includes(q) || (t.logical_name || "").toLowerCase().includes(q)) && (!unusedOnly || t.unused));
  const total = (S.srcTables || []).reduce((n, t) => n + t.columns, 0), used = (S.srcTables || []).reduce((n, t) => n + t.used, 0);
  $("#srcTables").innerHTML = `<p class="muted small" style="margin:0 0 8px">${used} of ${plural(total, "source column")} feed at least one target field.</p>`
    + (rows.length ? `<table class="grid"><thead><tr><th>Source table</th><th class="num">Columns</th><th style="min-width:160px">Used</th><th class="num">Not used</th><th></th></tr></thead><tbody>${rows.map(t => `<tr>
    <td class="mono">${esc(t.table)}${t.logical_name ? `<div class="muted small plain">${esc(t.logical_name)}</div>` : ""}</td><td class="num">${t.columns}</td>
    <td><div class="bar" style="margin:4px 0"><span style="width:${t.columns ? 100 * t.used / t.columns : 0}%"></span></div><span class="small muted">${t.used} of ${t.columns}${t.table_feeds ? ` · table feeds ${plural(t.table_feeds, "target table")}` : ""}</span></td>
    <td class="num">${t.unused}</td><td><button class="sm" data-src-table="${esc(t.id)}">Browse</button></td></tr>`).join("")}</tbody></table>` : `<div class="empty">No tables match.</div>`);
}
async function showSourceTable(id) {
  S.srcTable = id;
  try { S.srcDetail = await api(P(`/source-usage?table=${encodeURIComponent(id)}`)); } catch { S.srcTable = null; $("#srcDetail").innerHTML = ""; return; }
  renderSourceTable();
}
function renderSourceTable() {
  const r = S.srcDetail, unusedOnly = $("#srcColUnused")?.checked || false, t = r.table;
  const cols = r.columns.filter(c => !unusedOnly || !c.feeds.length), unused = r.columns.filter(c => !c.feeds.length).length;
  const feed = f => `<div class="feed">${statusPill(f.status)} <button class="linkish mono" data-open-t="${esc(f.target_table)}" data-open-c="${esc(f.target_column)}">${esc(f.target_table.split(".").pop())}${f.target_column ? "." + esc(f.target_column) : ""}</button>${f.role === "additional" ? ` <span class="muted small">(one of several sources)</span>` : ""}${f.transformation ? `<div class="small"><code>${esc(f.transformation)}</code></div>` : ""}</div>`;
  $("#srcDetail").innerHTML = `<div class="card"><div class="row" style="margin-bottom:4px"><h2 style="margin:0" class="mono">${esc(t.name)}</h2><span class="spacer"></span>
      <button class="sm" data-profile-sql>Profile query</button><button class="sm ghost" data-close-src>Close</button></div>
    <p class="muted small" style="margin-top:0">${esc([t.logical_name, t.description].filter(Boolean).join(" — "))}</p>
    ${r.feeds.length ? `<div class="small" style="margin-bottom:8px"><b>Whole table feeds:</b> ${r.feeds.map(feed).join("")}</div>` : ""}
    <label class="toggle"><input type="checkbox" id="srcColUnused" ${unusedOnly ? "checked" : ""}> Only columns nothing uses (${unused})</label>
    <div class="scroll"><table class="grid"><thead><tr><th>Source column</th><th>Feeds</th></tr></thead><tbody>${cols.map(c => `<tr>
      <td class="mono" style="min-width:240px"><b>${esc(c.name)}</b><div class="muted small plain">${esc([c.logical_name, c.data_type].filter(Boolean).join(" · "))}</div>${c.description ? `<div class="small plain">${esc(c.description)}</div>` : ""}<div class="plain">${profileLine(c.profile)}</div></td>
      <td>${c.feeds.length ? c.feeds.map(feed).join("") : `<span class="muted small">Not used by any target field yet</span>`}</td></tr>`).join("") || `<tr><td colspan="2" class="empty">Every column feeds a target field.</td></tr>`}</tbody></table></div></div>`;
}
$("#srcFilter").addEventListener("input", renderSrcTables);
$("#srcUnusedOnly").addEventListener("change", renderSrcTables);
$("#srcTables").addEventListener("click", e => { const b = e.target.closest("[data-src-table]"); if (b) showSourceTable(b.dataset.srcTable).then(() => $("#srcDetail").scrollIntoView({ behavior: "smooth" })); });
$("#srcDetail").addEventListener("change", e => { if (e.target.id === "srcColUnused") renderSourceTable(); });
$("#srcDetail").addEventListener("click", async e => {
  if (e.target.closest("[data-close-src]")) { S.srcTable = null; $("#srcDetail").innerHTML = ""; return; }
  if (e.target.closest("[data-profile-sql]")) {
    const t = S.srcDetail.table;
    try {
      await showSql(P(`/profile-sql?table=${encodeURIComponent(t.id)}`), "Profile query", `Profiles every column of ${t.name} in ${t.platform === "DATABRICKS" ? "Databricks" : "Snowflake"} SQL. Run it where you have access, check the result, save it as CSV, and upload it under Project setup → Column profiles.`);
    } catch (err) { toast(err.message); }
    return;
  }
  openField(e);
});
$("#sqlCopy").addEventListener("click", async () => {
  try { await navigator.clipboard.writeText($("#sqlText").value); toast("Query copied."); }
  catch { $("#sqlText").select(); toast("Select all and copy the query."); }
});

/* ---------------- bulk ---------------- */
const RECORDED = { Mapped: "mapped", "No source": "no_source", "Needs research": "needs_research" };
function bulkTable() {
  const B = S.bulk, rows = B.rows, reviewer = can("reviewer");
  const pill = d => { const k = { "Use this source": "use", "Likely source, confirm before using": "review", "Possible source, needs research": "research" }[d] || "no_source"; return `<span class="pill" style="color:var(--${k});background:var(--${k}-bg)">${esc({ use: "Use", review: "Confirm", research: "Research", no_source: "No source" }[k])}</span>`; };
  const open = rows.filter(r => r.status === "todo" && r.decision === "Use this source" && r.suggested_source_column);
  const counts = {}; rows.forEach(r => counts[STATUS[r.status].label] = (counts[STATUS[r.status].label] || 0) + 1);
  return `<div class="card"><div class="row" style="margin-bottom:6px"><h2 style="margin:0">${B.title}</h2><span class="spacer"></span>
      ${reviewer && open.length ? `<button class="sm" data-approve-all>Approve all ${open.length} “Use this source”</button>` : ""}${reviewer && queueRows().length ? `<button class="sm" data-bulk-queue>Review ${plural(queueRows().length, "open field")} one by one</button>` : ""}<span class="muted small">Download:</span><a class="btn sm primary" href="${xlsx(B.csv)}">Excel</a><a class="btn sm" href="${B.csv}">CSV</a></div>
    <div class="kpis">${Object.entries(B.counts).map(([k, v]) => `<div class="kpi"><b>${v}</b>${esc(k)}</div>`).join("")}<span class="spacer"></span>${Object.entries(counts).map(([k, v]) => `<div class="kpi"><b>${v}</b>${esc(k)}</div>`).join("")}</div>
    ${B.errors.length ? `<div class="warnbox">${B.errors.length} row(s) skipped: ${B.errors.slice(0, 5).map(e => esc(`${e.table}${e.column ? "." + e.column : ""} (${e.error})`)).join("; ")}</div>` : ""}
    <div class="scroll"><table class="grid"><thead><tr><th>Target</th><th>Recommended source</th><th>Confidence</th><th>Recommendation</th><th>Status</th><th>Check before using</th><th></th></tr></thead><tbody>${rows.map((r, i) => `<tr>
      <td class="mono">${esc(r.target_table.split(".").pop())}.<b>${esc(r.target_column)}</b><div class="muted small">${esc(r.target_datatype)}</div></td>
      <td class="mono">${r.suggested_source_table ? esc(r.suggested_source_table.split(".").pop()) + ".<b>" + esc(r.suggested_source_column) + "</b>" : "—"}<div class="muted small">${esc(r.source_business_name)}</div></td>
      <td class="num">${Math.round(r.confidence)}</td><td>${pill(r.decision)}</td>
      <td>${statusPill(r.status)}${r.mapped ? `<div class="mono small muted">${esc(r.mapped)}</div>` : ""}</td>
      <td class="small muted" style="min-width:200px">${esc(r.checks_before_use.split(" | ")[0] || "")}</td>
      <td style="white-space:nowrap">${reviewer && r.status === "todo" && r.suggested_source_column ? `<button class="sm primary" data-row-approve="${i}">Approve</button> ` : ""}${reviewer && r.status === "todo" ? `<button class="sm" data-row-pick="${i}">Other…</button> <button class="sm ghost" data-row-none="${i}">No source</button> ` : ""}<button class="sm ghost" data-open-t="${esc(r.target_table)}" data-open-c="${esc(r.target_column)}">Open</button></td></tr>`).join("")}</tbody></table></div></div>`;
}
function showBulk(rows, title, csv, counts, errors = []) {
  S.bulk = { rows: rows.map(r => ({ ...r, status: r.status || RECORDED[r.reviewer_status] || "todo", mapped: r.mapped || (r.mapped_source_table ? `${r.mapped_source_table.split(".").pop()}.${r.mapped_source_column}` : "") })), title, csv, counts, errors };
  $("#bulkOut").innerHTML = bulkTable();
}
const rowTarget = r => ({ table: r.target_table, column: r.target_column });
const queueRows = () => (S.bulk?.rows || []).filter(r => r.status === "todo").concat((S.bulk?.rows || []).filter(r => r.status === "needs_research")).filter(r => r.target_column);
function markRow(i, status, mapped = "") { Object.assign(S.bulk.rows[i], { status, mapped }); $("#bulkOut").innerHTML = bulkTable(); }
$("#bulkOut").addEventListener("click", async e => {
  if (openField(e)) return;
  const B = S.bulk; if (!B) return;
  if (e.target.closest("[data-bulk-queue]")) { startQueue("the bulk results", queueRows().map(r => ({ table: r.target_table, column: r.target_column }))); return; }
  const ap = e.target.closest("[data-row-approve]"), pk = e.target.closest("[data-row-pick]"), no = e.target.closest("[data-row-none]");
  if (ap) {
    const i = +ap.dataset.rowApprove, r = B.rows[i];
    openDecision({ decision: "approved", target: rowTarget(r), score: r.confidence, source: { table: r.suggested_source_table, column: r.suggested_source_column },
      after: () => markRow(i, "mapped", `${r.suggested_source_table.split(".").pop()}.${r.suggested_source_column}`) });
  } else if (pk) {
    const i = +pk.dataset.rowPick; pickSource(rowTarget(B.rows[i]), () => markRow(i, "mapped", srcPick ? srcPick.value.split(".").slice(-2).join(".") : ""));
  } else if (no) {
    const i = +no.dataset.rowNone; openDecision({ decision: "no_source", target: rowTarget(B.rows[i]), source: null, after: () => markRow(i, "no_source") });
  } else if (e.target.closest("[data-approve-all]")) {
    const open = B.rows.map((r, i) => [r, i]).filter(([r]) => r.status === "todo" && r.decision === "Use this source" && r.suggested_source_column);
    if (!confirm(`Approve ${plural(open.length, "suggested mapping")} labeled “Use this source”? Each is recorded under your name and can be changed later.`)) return;
    try {
      await api(P("/feedback/batch"), { method: "POST", body: JSON.stringify({ decisions: open.map(([r]) => ({ target_table: r.target_table, target_column: r.target_column, source_table: r.suggested_source_table, source_column: r.suggested_source_column, decision: "approved", confidence: r.confidence, mapping_type: "direct", reviewer: S.config.user || store.get("reviewer") || "bulk review", note: "Approved in bulk from “Use this source”." })) }) });
      open.forEach(([r, i]) => Object.assign(B.rows[i], { status: "mapped", mapped: `${r.suggested_source_table.split(".").pop()}.${r.suggested_source_column}` }));
      $("#bulkOut").innerHTML = bulkTable(); toast(`Approved ${plural(open.length, "mapping")}.`);
    } catch (err) { toast(err.message); }
  }
});
$("#mapBtn").addEventListener("click", async () => {
  if (!$("#mapTable").value) { $("#mapTable").focus(); return; }
  busy($("#bulkOut"), "Mapping every column…");
  try {
    const r = await api(P("/map-table"), { method: "POST", body: JSON.stringify({ table: $("#mapTable").value }) });
    const prog = await api(P(`/progress?table=${encodeURIComponent(r.target.id)}`));
    const rec = Object.fromEntries(prog.columns.map(c => [c.column, c]));
    const rows = r.columns.map(c => { const top = c.advice.decision !== "no_source" ? c.candidates[0] : null, p = rec[c.target.column.name] || {}; return { target_table: c.target.table.name, target_column: c.target.column.name, target_datatype: c.target.column.data_type || "", decision: c.advice.label, confidence: c.recommendation.confidence, suggested_source_table: top ? top.source_table.name : "", suggested_source_column: top ? top.source_column.name : "", source_business_name: top ? top.source_column.logical_name || "" : "", checks_before_use: c.advice.checks.join(" | "), status: p.status || "todo", mapped: p.source ? p.source.split(".").slice(-2).join(".") : "" }; });
    const counts = {}; rows.forEach(x => counts[x.decision] = (counts[x.decision] || 0) + 1);
    showBulk(rows, `${esc(r.target.name)} ← ${esc(r.table.candidates[0]?.source_table.name || "no table match")}`, P(`/map-table.csv?table=${encodeURIComponent(r.target.id)}`), counts);
  } catch (err) { $("#bulkOut").innerHTML = `<div class="card err">${esc(err.message)}</div>`; }
});
async function runBulk(file) {
  if (!file) return;
  busy($("#bulkOut"), `Matching fields from ${file.name}…`);
  const fd = new FormData(); fd.append("file", file); fd.append("rerank", $("#bulkAi").checked);
  try {
    const r = await api(P("/bulk"), { method: "POST", body: fd });
    showBulk(r.rows, `${r.rows.length} fields from ${esc(file.name)}`, P(`/exports/${r.export}.csv`), r.counts, r.errors);
  } catch (err) { $("#bulkOut").innerHTML = `<div class="card err">${esc(err.message)}</div>`; }
}
$("#bulkFile").addEventListener("change", e => runBulk(e.target.files[0]));
function dropzone(el, onFile) {
  el.addEventListener("dragover", e => { e.preventDefault(); el.classList.add("over"); });
  el.addEventListener("dragleave", () => el.classList.remove("over"));
  el.addEventListener("drop", e => { e.preventDefault(); el.classList.remove("over"); onFile(e.dataTransfer.files[0]); });
}
dropzone($("#bulkDrop"), runBulk);
dropzone($("#importDrop"), importReview);
$("#templateLink").addEventListener("click", e => {
  e.preventDefault();
  const blob = new Blob(["target_table,target_column\nmy_catalog.sales.orders,order_total_amount\nmy_catalog.sales.orders,\n"], { type: "text/csv" });
  const a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = "bulk_mapping_template.csv"; a.click();
});

/* ---------------- setup ---------------- */
const unityNames = saved => Object.entries(saved).flatMap(([c, schemas]) => schemas.map(s => `${c}.${s}`)).join(", ");
function metaCard(side, n, title, blurb) {
  const p = S.project || {}, rep = p[`${side}_report`];
  return `<h2><span class="step-n ${rep ? "done" : ""}">${n}</span>${title}</h2><p class="muted small" style="margin-top:0">${blurb}</p>
    ${rep ? `<div class="stat"><span><b>${rep.tables}</b> table${rep.tables === 1 ? "" : "s"}</span><span><b>${rep.columns}</b> column${rep.columns === 1 ? "" : "s"}</span><span><b>${rep.with_description}%</b> described</span></div>
      <div class="muted small" style="margin-top:4px">${esc(rep.file)} · ${esc((rep.platforms || []).join(", "))} · ${esc((rep.uploaded_at || "").slice(0, 10))}</div>
      ${rep.tips?.length ? `<ul class="tips">${rep.tips.map(t => `<li>${esc(t)}</li>`).join("")}</ul>` : ""}` : ""}
    ${!can("owner") ? `<p class="muted small">Only project owners can replace metadata.</p>` : `<div class="row" style="margin-top:12px"><label for="${side}Platform" class="hide">Platform</label><select id="${side}Platform" style="width:auto"><option value="SNOWFLAKE">Snowflake</option><option value="DATABRICKS">Databricks</option></select><span class="muted small">default platform</span></div>
    <div class="drop" data-side="${side}">${rep ? "Replace: drop" : "Drop"} a CSV or Excel file here or <label for="${side}File" style="display:inline;color:var(--accent);cursor:pointer;font-size:inherit">browse</label><input type="file" id="${side}File" accept=".csv,.xlsx" class="hide"></div>
    ${S.config.unity_import ? `<div class="row" style="margin-top:10px"><button class="sm" data-unity="${side}">Import from Unity Catalog…</button>${p[`${side}_unity`] ? `<button class="sm" data-unity-refresh="${side}" title="Read the same schemas again: ${esc(unityNames(p[`${side}_unity`]))}">Refresh</button>` : ""}</div>` : ""}
    <div class="small" id="${side}Msg"></div>`}`;
}
function renderSetup() {
  const p = S.project;
  renderDeleted();
  if (!p) {
    $("#setupTitle").textContent = "Create your first project";
    $("#setupLead").textContent = "Select New in the top bar to create a project, then upload metadata.";
    ["#srcCard", "#tgtCard", "#docCard", "#profileCard"].forEach(s => $(s).innerHTML = ""); return;
  }
  $("#setupTitle").textContent = p.name;
  $("#setupLead").innerHTML = esc((p.description ? p.description + " " : "") + (p.ready ? "This project is ready. Replace files at any time; changes apply immediately." : "Upload metadata for both organizations to start matching."))
    + (p.sample ? ` <a href="/api/samples/${encodeURIComponent(p.sample)}.zip" download>Download this sample's files</a>.` : "")
    + (p.restored ? ` <span class="small">Restored from a backup made on ${esc(p.restored.backup_made_at.slice(0, 10))}.</span>` : "");
  $("#backupLink").href = P("/backup.zip");
  $("#srcCard").innerHTML = metaCard("source", 1, "Source metadata", "The organization or system you are migrating from.");
  $("#tgtCard").innerHTML = metaCard("target", 2, "Target metadata", "The data products you are building, in Snowflake or Databricks.");
  const files = p.knowledge_files || [];
  $("#docCard").innerHTML = `<h2><span class="step-n ${files.length ? "done" : ""}">3</span>Reference documents</h2>
    <p class="muted small" style="margin-top:0">Optional but powerful: earlier S2T mapping sheets (.csv, .xlsx), Slack channel exports (.json), notes (.md, .txt) and a glossary of your own word equivalences (.csv with <code>term,equivalent</code> columns, e.g. <code>person,patient</code>).</p>
    ${files.length ? `<table class="grid small"><tbody>${files.map(f => `<tr><td class="mono">${esc(f)}</td><td style="text-align:right">${can("owner") ? `<button class="sm ghost" data-rm="${esc(f)}" aria-label="Remove ${esc(f)}">Remove</button>` : ""}</td></tr>`).join("")}</tbody></table>` : ""}
    ${can("reviewer") ? `<div class="drop" data-side="docs">Drop a document here or <label for="docFile" style="display:inline;color:var(--accent);cursor:pointer;font-size:inherit">browse</label><input type="file" id="docFile" accept=".csv,.xlsx,.json,.md,.txt" class="hide"></div>
    <div class="small" id="docsMsg"></div>` : ""}
    ${p.ready ? `<div class="row" style="margin-top:8px"><a class="btn primary sm" href="#find">Start finding sources</a></div>` : ""}`;
  if (can("owner")) ["source", "target"].forEach(side => {
    const rep = p[`${side}_report`]; if (rep && rep.platforms?.length === 1) $(`#${side}Platform`).value = rep.platforms[0];
    $(`#${side}File`).addEventListener("change", e => uploadMeta(side, e.target.files[0]));
    dropzone(document.querySelector(`.drop[data-side=${side}]`), f => uploadMeta(side, f));
  });
  $("#profileCard").innerHTML = profileCard();
  if (can("owner")) ["source", "target"].forEach(side => {
    const drop = document.querySelector(`.drop[data-profile=${side}]`); if (!drop) return;
    $(`#${side}ProfFile`).addEventListener("change", e => uploadProfile(side, e.target.files[0]));
    dropzone(drop, f => uploadProfile(side, f));
  });
  if (can("reviewer")) {
    $("#docFile").addEventListener("change", e => uploadDoc(e.target.files[0]));
    dropzone(document.querySelector(".drop[data-side=docs]"), uploadDoc);
  }
  renderSharing();
  renderNotify();
}

/* ---------------- notifications ---------------- */
async function renderNotify() {
  const card = $("#notifyCard");
  if (!S.project || !can("owner")) { card.classList.add("hide"); return; }
  let n;
  try { n = await api(P("/notifications")); } catch { card.classList.add("hide"); return; }
  card.classList.remove("hide");
  const when = a => esc(a.at.slice(0, 16).replace("T", " "));
  card.innerHTML = `<h2>Notifications</h2>
    <p class="muted small" style="margin-top:0">Tell your team when fields are assigned, commented on or signed off, so nobody has to check the app to find their work.</p>
    <label for="notifyUrl">Slack or Microsoft Teams channel webhook</label>
    ${n.webhook_set ? `<p class="small" style="margin:2px 0 6px">Posting to <b>${esc(n.webhook_host)}</b> <span class="muted">(${esc(n.webhook_hint)})</span>. Paste a new URL to replace it.</p>` : ""}
    <div class="row"><input id="notifyUrl" type="url" autocomplete="off" spellcheck="false" placeholder="${n.webhook_set ? "Leave blank to keep the current webhook" : "https://hooks.slack.com/services/…"}" style="flex:1;min-width:220px">
      ${n.webhook_set ? `<button class="sm ghost" id="notifyRemove">Remove</button>` : ""}</div>
    <details class="more small"><summary>How to get a webhook URL</summary>
      <p class="muted"><b>Slack:</b> add the Incoming Webhooks app to the channel and copy its webhook URL. <b>Teams:</b> in the channel, open Workflows and choose “Post to a channel when a webhook request is received”, then copy the URL it gives you. Anyone with the URL can post to the channel, so only owners see these settings.</p></details>
    <fieldset class="checks" style="margin-top:10px"><legend class="small"><b>Post to the channel when</b></legend>
      ${Object.entries(n.event_names).map(([k, label]) => `<label class="toggle"><input type="checkbox" data-notify-event="${k}" ${n.events.includes(k) ? "checked" : ""}> ${esc(label)}</label>`).join("")}</fieldset>
    <p class="small" style="margin:14px 0 6px"><b>Email</b></p>
    <label class="toggle"><input type="checkbox" id="notifyEmail" ${n.email && n.email_available ? "checked" : ""} ${n.email_available ? "" : "disabled"}> Email people when a field is assigned to them, or someone comments on a field they're assigned to or discussing</label>
    ${n.email_available ? "" : `<p class="muted small" style="margin:2px 0 0 24px">Email is off on this server. An administrator turns it on by setting <code>SCHEMA_COMPASS_SMTP_HOST</code> and <code>SCHEMA_COMPASS_SMTP_FROM</code>.</p>`}
    <div class="row" style="margin-top:12px"><button class="sm primary" id="notifySave">Save</button><button class="sm" id="notifyTest" ${n.webhook_set ? "" : "disabled title=\"Save a webhook first\""}>Send a test message</button></div>
    ${n.recent.length ? `<details class="more small" style="margin-top:10px"><summary>Recent deliveries</summary><table class="grid small"><tbody>${n.recent.map(a => `<tr><td class="muted" style="white-space:nowrap">${when(a)}</td><td>${a.action === "notification_sent" ? "Sent" : `<span class="err">Failed</span>`}</td><td>${esc(a.channel)} · ${esc(a.to)}</td><td class="muted">${esc(a.event)}${a.error ? `: ${esc(a.error)}` : ""}</td></tr>`).join("")}</tbody></table></details>` : ""}`;
  const save = async webhook => {
    const events = [...card.querySelectorAll("[data-notify-event]:checked")].map(c => c.dataset.notifyEvent);
    try {
      await api(P("/notifications"), { method: "PUT", body: JSON.stringify({ webhook, events, email: n.email_available ? $("#notifyEmail").checked : n.email }) });
      toast(webhook === "" ? "Webhook removed." : "Notification settings saved."); renderNotify();
    } catch (err) { toast(err.message); }
  };
  $("#notifySave").addEventListener("click", () => save($("#notifyUrl").value.trim() || null));
  $("#notifyRemove")?.addEventListener("click", () => save(""));
  $("#notifyTest").addEventListener("click", async e => {
    e.target.disabled = true;
    try { await api(P("/notifications/test"), { method: "POST" }); toast("Test message sent. Check the channel."); }
    catch (err) { toast(err.message); } finally { e.target.disabled = false; }
  });
}

/* ---------------- sharing and activity ---------------- */
async function renderSharing() {
  const p = S.project, card = $("#shareCard");
  if (!p || !can("owner")) { card.classList.add("hide"); return; }
  card.classList.remove("hide");
  if (S.config.auth === "local") {
    card.innerHTML = `<h2>Sharing</h2><p class="muted small" style="margin:0">This server runs in single-user mode. To share projects and give people roles, run it behind your sign-in system with <code>SCHEMA_COMPASS_AUTH=proxy</code> (Databricks Apps does this automatically). See Deploy for a team in the README.</p>`;
    return;
  }
  const members = Object.entries(p.members || {});
  const roleSelect = (email, role) => `<select data-member="${esc(email)}" aria-label="Role for ${esc(email)}" style="width:auto;padding:4px 8px">${["viewer", "reviewer", "owner"].map(r => `<option ${r === role ? "selected" : ""}>${r}</option>`).join("")}</select>`;
  let activity = [];
  try { activity = await api(P("/audit?limit_rows=25")); } catch {}
  card.innerHTML = `<h2>Sharing</h2>
    <p class="muted small" style="margin-top:0"><b>Viewers</b> can search and export. <b>Reviewers</b> can also approve or reject mappings, add documents, run bulk mapping and use AI review. <b>Owners</b> can also replace metadata, manage people and delete the project.</p>
    <div class="row"><label for="visSel" style="margin:0">Who can see this project</label>
      <select id="visSel" style="width:auto"><option value="members">Only the people listed below</option><option value="everyone">Everyone signed in (as viewers)</option></select></div>
    ${members.length ? `<table class="grid small" style="margin-top:10px"><tbody>${members.map(([email, role]) => `<tr><td>${esc(email)}</td><td>${roleSelect(email, role)}</td><td style="text-align:right"><button class="sm ghost" data-remove-member="${esc(email)}">Remove</button></td></tr>`).join("")}</tbody></table>`
      : `<p class="muted small">No one is listed yet, so everyone signed in can review this project. Add people to make it private to them.</p>`}
    <form class="row" id="addMember" style="margin-top:10px"><input id="memberEmail" type="email" placeholder="name@company.com" style="max-width:280px" required>
      <select id="memberRole" style="width:auto"><option>viewer</option><option selected>reviewer</option><option>owner</option></select><button class="sm primary">Add person</button></form>
    <details class="more" style="margin-top:14px"><summary>Recent activity</summary>
      ${activity.length ? `<table class="grid small"><tbody>${activity.map(a => `<tr><td class="muted" style="white-space:nowrap">${esc(a.at.slice(0, 16).replace("T", " "))}</td><td>${esc(a.user)}</td><td>${esc(a.action.replace(/_/g, " "))}</td><td class="muted">${esc(Object.entries(a).filter(([k]) => !["at", "user", "action"].includes(k)).map(([k, v]) => `${k}: ${v}`).join(", "))}</td></tr>`).join("")}</tbody></table>` : `<p class="muted small">No activity yet.</p>`}
    </details>`;
  $("#visSel").value = p.visibility || "members";
  $("#visSel").addEventListener("change", async e => { try { S.project = await api(P("/visibility"), { method: "POST", body: JSON.stringify({ visibility: e.target.value }) }); toast("Visibility updated."); } catch (err) { toast(err.message); } });
  $("#addMember").addEventListener("submit", async e => { e.preventDefault(); await changeMember($("#memberEmail").value, $("#memberRole").value); });
  card.querySelectorAll("[data-member]").forEach(s => s.addEventListener("change", e => changeMember(e.target.dataset.member, e.target.value)));
  card.querySelectorAll("[data-remove-member]").forEach(b => b.addEventListener("click", e => { if (confirm(`Remove ${e.target.dataset.removeMember} from this project?`)) changeMember(e.target.dataset.removeMember, null); }));
}
async function changeMember(email, role) {
  try { await api(P("/members"), { method: "POST", body: JSON.stringify({ email, role }) }); S.project = await api(P("")); renderSharing(); toast(role ? `${email} is now a ${role}.` : `${email} was removed.`); }
  catch (err) { toast(err.message); }
}
async function uploadMeta(side, file) {
  if (!file) return;
  $(`#${side}Msg`).textContent = "Reading " + file.name + "…";
  const fd = new FormData(); fd.append("file", file); fd.append("platform", $(`#${side}Platform`).value);
  try {
    const r = await api(P(`/metadata/${side}`), { method: "POST", body: fd }); S.project = await api(P("")); renderSetup(); toast(`Loaded ${plural(r.tables, "table")} and ${plural(r.columns, "column")}.`);
    showStale(side, r);
  }
  catch (err) { $(`#${side}Msg`).innerHTML = `<span class="err">${esc(err.message)}</span>`; }
}
function showStale(side, r) {
  if (r.stale_decisions) $(`#${side}Msg`).insertAdjacentHTML("beforeend", `<div class="warnbox"><b>${plural(r.stale_decisions, "recorded decision")} may be out of date.</b> Columns were dropped or renamed, or data types changed. <a href="#reviews">Recheck them on the Decisions page</a>.</div>`);
}

/* ---------------- Unity Catalog import ---------------- */
const changeText = c => [[c.added_tables, "new table"], [c.removed, "table", "removed"], [c.added_columns, "new column"], [c.removed_columns, "column", "removed"], [c.retyped_columns, "column", "with a new type"]]
  .filter(([n]) => n).map(([n, w, after]) => plural(n, w) + (after ? ` ${after}` : "")).join(", ") || "nothing changed";
async function unityPost(side, body) {
  // Returns null when the person decides not to remove tables.
  const send = confirm => api(P(`/unity/${side}`), { method: "POST", body: JSON.stringify({ ...body, confirm }) });
  let r = await send(false);
  if (r.needs_confirmation) {
    const c = r.changes, more = c.removed - c.removed_tables.length;
    if (!confirm(`${plural(c.removed, "table")} in this project won't be in it afterwards:\n\n${c.removed_tables.join("\n")}${more > 0 ? `\n…and ${more} more` : ""}\n\nDecisions already made are kept and marked to recheck. Continue?`)) return null;
    r = await send(true);
  }
  S.project = await api(P("")); renderSetup();
  $(`#${side}Msg`).innerHTML = `<p class="small" style="margin:8px 0 0">${body.refresh ? "Refreshed" : "Imported"}: ${esc(changeText(r.changes))}.</p>`
    + (r.skipped ? `<div class="warnbox"><b>${plural(r.skipped, "table")} skipped.</b> Databricks lists no columns for ${r.skipped === 1 ? "it" : "them"}: <span class="mono">${esc(r.skipped_tables.join(", "))}</span>${r.skipped > r.skipped_tables.length ? " and more" : ""}. To include ${r.skipped === 1 ? "it" : "them"}, upload the columns in a file.</div>` : "");
  showStale(side, r);
  return r;
}
async function openUnity(side) {
  const dlg = $("#unityDlg"), msg = $("#unityMsg"), select = $("#unityCatalog");
  S.unitySide = side;
  $("#unityTitle").textContent = `Import ${side} metadata from Unity Catalog`;
  $("#unityMode").classList.toggle("hide", !S.project[`${side}_ready`]);
  $("#unityForm").querySelector(`[name=unityMode][value=${S.project[`${side}_unity`] ? "keep" : "replace"}]`).checked = true;
  select.innerHTML = ""; select.disabled = true; $("#unitySchemas").innerHTML = ""; $("#unityGo").disabled = true;
  msg.textContent = "Loading catalogs… The SQL warehouse may need a moment to start.";
  if (!dlg.open) dlg.showModal();
  try {
    const { catalogs } = await api(P("/unity/catalogs"));
    msg.textContent = catalogs.length ? "" : "You don't have access to any catalogs.";
    select.innerHTML = `<option value="">Choose a catalog</option>` + catalogs.map(c => `<option>${esc(c)}</option>`).join("");
    select.disabled = !catalogs.length;
  } catch (err) { msg.innerHTML = `<span class="err">${esc(err.message)}</span>`; }
}
const unityPicked = () => [...document.querySelectorAll("#unitySchemas [data-schema]:checked")].map(c => c.value);
function unityCount() { const n = unityPicked().length; $("#unityGo").disabled = !n; $("#unityGo").textContent = n ? `Import ${plural(n, "schema")}` : "Import"; }
$("#unityCatalog").addEventListener("change", async e => {
  const catalog = e.target.value, box = $("#unitySchemas"), msg = $("#unityMsg");
  box.innerHTML = ""; unityCount(); if (!catalog) return;
  msg.textContent = "Loading schemas…";
  try {
    const { schemas } = await api(P(`/unity/schemas?catalog=${encodeURIComponent(catalog)}`));
    if ($("#unityCatalog").value !== catalog) return;  // another catalog was chosen meanwhile
    msg.textContent = schemas.length ? "" : "No schemas with tables you can see in this catalog.";
    const saved = S.project[`${S.unitySide}_unity`]?.[catalog] || [];
    box.innerHTML = schemas.length ? `<div class="small"><b>Schemas</b></div><div class="unity-list">${schemas.map(s => `<label class="toggle"><input type="checkbox" data-schema value="${esc(s.name)}" ${saved.includes(s.name) ? "checked" : ""}> <span class="mono">${esc(s.name)}</span> <span class="muted small">${plural(s.tables, "table")}</span></label>`).join("")}</div>` : "";
    unityCount();
  } catch (err) { if ($("#unityCatalog").value === catalog) msg.innerHTML = `<span class="err">${esc(err.message)}</span>`; }
});
$("#unitySchemas").addEventListener("change", unityCount);
$("#unityGo").addEventListener("click", async () => {
  const msg = $("#unityMsg"), go = $("#unityGo"), project = S.pid;
  const keep = !$("#unityMode").classList.contains("hide") && $("#unityForm").querySelector("[name=unityMode]:checked").value === "keep";
  go.disabled = true; msg.textContent = "Importing…";
  try {
    const r = await unityPost(S.unitySide, { catalog: $("#unityCatalog").value, schemas: unityPicked(), keep_others: keep });
    msg.textContent = "";
    if (r && S.pid === project) { $("#unityDlg").close(); toast(`Imported. The project has ${plural(r.tables, "table")} and ${plural(r.columns, "column")} on this side.`); }
  } catch (err) { msg.innerHTML = `<span class="err">${esc(err.message)}</span>`; }
  unityCount();
});
document.addEventListener("click", async e => {
  const open = e.target.closest("[data-unity]"); if (open) { openUnity(open.dataset.unity); return; }
  const again = e.target.closest("[data-unity-refresh]"); if (!again) return;
  const side = again.dataset.unityRefresh; again.disabled = true; again.textContent = "Refreshing…";
  try { if (!await unityPost(side, { refresh: true })) renderSetup(); }
  catch (err) { renderSetup(); $(`#${side}Msg`).innerHTML = `<span class="err">${esc(err.message)}</span>`; }
});
function profileCard() {
  const p = S.project, owner = can("owner");
  const side = (s, label) => {
    const rep = p[`${s}_profile_report`];
    return `<div><h3>${label}</h3>${rep ? `<div class="small"><b>${rep.columns}</b> column${rep.columns === 1 ? "" : "s"} profiled${rep.with_samples ? `, ${rep.with_samples} with examples` : ""} <span class="muted">· ${esc(rep.file)} · ${esc(rep.uploaded_at.slice(0, 10))}</span>
        ${rep.unmatched ? `<div class="muted">${plural(rep.unmatched, "row")} didn't match a column${rep.unmatched_examples?.length ? `, e.g. ${esc(rep.unmatched_examples.slice(0, 3).join(", "))}` : ""}.</div>` : ""}</div>` : `<div class="muted small">None uploaded.</div>`}
      ${owner && p[`${s}_ready`] ? `<div class="drop" data-profile="${s}">${rep ? "Replace: drop" : "Drop"} a profile file here or <label for="${s}ProfFile" style="display:inline;color:var(--accent);cursor:pointer;font-size:inherit">browse</label><input type="file" id="${s}ProfFile" accept=".csv,.xlsx" class="hide"></div>
        ${rep ? `<button class="sm ghost" data-rm-profile="${s}">Remove ${s} profiles</button>` : ""}<div class="small" id="${s}ProfMsg"></div>` : owner ? `<div class="muted small">Upload the ${s} metadata first.</div>` : ""}</div>`;
  };
  return `<h2>Column profiles <span class="muted" style="font-weight:400">(optional)</span></h2>
    <p class="muted small" style="margin-top:0">A few statistics per column (rows, share empty, distinct values, range and a few examples) shown next to each candidate, so you can confirm a mapping at a glance. Schema Compass never reads your data: an owner runs a query, checks the result and uploads it. Get a ready-made query for any table under <a href="#sources">Sources</a> → Profile query, or <a href="#" data-profile-template>download a template</a>. Leave example values out for sensitive columns.</p>
    <div class="cols2">${side("source", "Source")}${side("target", "Target")}</div>`;
}
async function uploadProfile(side, file) {
  if (!file) return;
  $(`#${side}ProfMsg`).textContent = "Reading " + file.name + "…";
  const fd = new FormData(); fd.append("file", file);
  try { const r = await api(P(`/profiles/${side}`), { method: "POST", body: fd }); S.project = await api(P("")); renderSetup(); toast(`Profiled ${plural(r.columns, "column")}${r.unmatched ? `; ${r.unmatched} unmatched` : ""}.`); }
  catch (err) { $(`#${side}ProfMsg`).innerHTML = `<span class="err">${esc(err.message)}</span>`; }
}
$("#profileCard").addEventListener("click", async e => {
  if (e.target.closest("[data-profile-template]")) {
    e.preventDefault();
    const blob = new Blob(["table_name,column_name,row_count,null_pct,distinct_count,min_value,max_value,sample_values\nSALES.ORDERS,ORDER_ID,120000,0,120000,1,120000,\nSALES.ORDERS,STATUS,120000,0.4,5,CANCELLED,SHIPPED,OPEN|SHIPPED|CANCELLED\n"], { type: "text/csv" });
    const a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = "column_profile_template.csv"; a.click(); return;
  }
  const rm = e.target.closest("[data-rm-profile]"); if (!rm || !confirm(`Remove the ${rm.dataset.rmProfile} column profiles?`)) return;
  try { await api(P(`/profiles/${rm.dataset.rmProfile}`), { method: "DELETE" }); S.project = await api(P("")); renderSetup(); toast("Profiles removed."); } catch (err) { toast(err.message); }
});
async function uploadDoc(file) {
  if (!file) return;
  $("#docsMsg").textContent = "Reading " + file.name + "…";
  const fd = new FormData(); fd.append("file", file);
  try { const r = await api(P("/knowledge"), { method: "POST", body: fd }); S.project = await api(P("")); renderSetup(); toast(`Added ${plural(r.passages, "passage")}${r.mappings ? `, ${plural(r.mappings, "S2T row")}` : ""}.`); }
  catch (err) { $("#docsMsg").innerHTML = `<span class="err">${esc(err.message)}</span>`; }
}
$("#docCard").addEventListener("click", async e => {
  const f = e.target.dataset.rm; if (!f || !confirm(`Remove ${f} from this project?`)) return;
  await api(P(`/knowledge/${encodeURIComponent(f)}`), { method: "DELETE" }); S.project = await api(P("")); renderSetup();
});

/* ---------------- boot ---------------- */
(async () => {
  try {
    S.config = await api("/api/config");
    applyRole();
    $("#aiHint").textContent = S.config.ai_review ? `Claude (${S.config.ai_review}) double-checks the shortlist and writes a load rule.` : "AI review is off on this server (no Anthropic credentials).";
    $("#maxAi").textContent = S.config.max_ai_bulk;
    if (S.config.user) $("#who").value = S.config.user;
    await loadProjects();
    await followLink();
  } catch (err) {
    $("#findOut").innerHTML = err.status === 401
      ? `<div class="card err">Please sign in. This server only accepts requests through your organization's sign-in.</div>`
      : `<div class="card err">Could not reach the server: ${esc(err.message)}</div>`;
  }
})();
