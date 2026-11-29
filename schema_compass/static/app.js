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
  $("#dangerCard").classList.toggle("hide", !S.project || !can("owner"));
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
}
window.addEventListener("hashchange", route);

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
  $("#findOut").innerHTML = ""; $("#bulkOut").innerHTML = "";
  ["#tTable", "#tColumn", "#mapTable"].forEach(s => $(s).value = "");
  renderExamples();
  applyRole();
  if (!S.project.ready && location.hash !== "#setup") location.hash = "#setup";
  route();
}
$("#projectSel").addEventListener("change", e => { S.pid = e.target.value; loadProject(); });
$("#newProjectBtn").addEventListener("click", async () => {
  $("#pName").value = ""; $("#pDesc").value = ""; $("#projectDlg").showModal();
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
$("#projectDlg").addEventListener("close", async () => {
  if ($("#projectDlg").returnValue !== "ok" || !$("#pName").value.trim()) return;
  try { const p = await api("/api/projects", { method: "POST", body: JSON.stringify({ name: $("#pName").value, description: $("#pDesc").value }) });
    location.hash = "#setup"; await loadProjects(p.id); toast("Project created. Upload metadata to begin."); } catch (e) { toast(e.message); }
});
$("#deleteProject").addEventListener("click", async () => {
  if (!S.pid || !confirm(`Delete project "${S.project.name}"? It is hidden; its files are kept.`)) return;
  await api(P(""), { method: "DELETE" }); store.set("project", ""); await loadProjects(); toast("Project deleted.");
});

/* ---------------- typeahead ---------------- */
function typeahead(input, fetcher, onPick) {
  const wrap = input.parentElement; let list = null, items = [], idx = -1, timer;
  const close = () => { list?.remove(); list = null; idx = -1; input.setAttribute("aria-expanded", "false"); };
  const render = () => {
    close(); if (!items.length) return;
    list = document.createElement("ul"); list.setAttribute("role", "listbox");
    list.innerHTML = items.map((it, i) => `<li role="option" data-i="${i}" aria-selected="${i === idx}"><span><span class="v">${esc(it.value)}</span>${it.label ? `<br><span class="muted small">${esc(it.label)}</span>` : ""}</span><span class="d">${esc(it.detail || "")}${it.columns ? `<br>${it.columns} cols` : ""}</span></li>`).join("");
    list.addEventListener("mousedown", e => { const li = e.target.closest("li"); if (li) { e.preventDefault(); pick(+li.dataset.i); } });
    wrap.append(list); input.setAttribute("aria-expanded", "true");
  };
  const pick = i => { input.value = items[i].value; close(); onPick && onPick(items[i]); };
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

function renderResult(r) {
  S.result = r;
  const a = r.advice, rec = r.recommendation, t = r.target, top = r.candidates[0];
  const tItem = t.column || t.table;
  const color = DECISION_COLOR[a.decision];
  const canDecide = top && a.decision !== "no_source" && can("reviewer");
  const sameName = (a, b) => (a || "").toLowerCase() === (b || "").toLowerCase();
  const example = (S.project?.examples || []).find(e => sameName(e.table, t.table.name) && sameName(e.column, t.column ? t.column.name : ""));
  const decision = `
  ${example ? `<div class="card small" style="padding:10px 16px"><b>Sample walkthrough:</b> ${esc(example.what)}</div>` : ""}
  <div class="card decision" style="--dc:var(--${color})">
    <div class="label">${esc(a.label)}</div>
    <div class="headline">${esc(a.headline)}</div>
    <div class="target-line">For <span class="mono">${esc(t.table.name)}${t.column ? "." + esc(t.column.name) : ""}</span>${describe(tItem) ? " · " + describe(tItem) : ""}${tItem.description ? ` — ${esc(tItem.description)}` : ""}</div>
    <div class="meter"><b>${Math.round(rec.confidence)}</b><span class="muted small">/ 100 confidence</span><div class="track"><div class="fill" style="width:${Math.min(100, rec.confidence)}%"></div></div></div>
    ${top && canDecide ? `<div class="small muted">Source: ${describe(top.source_column || top.source_table)}${(top.source_column || top.source_table).description ? " — " + esc((top.source_column || top.source_table).description) : ""}</div>` : ""}
    <div class="cols2">
      <div><h3>Why</h3><ul class="list">${a.why.map(x => `<li>${esc(x)}</li>`).join("")}</ul></div>
      <div><h3>${a.decision === "no_source" ? "What to do next" : "Check before using"}</h3>${a.checks.length ? `<ul class="list checks">${a.checks.map(x => `<li>${esc(x)}</li>`).join("")}</ul>` : `<p class="muted small" style="margin:0">Nothing flagged. A quick look at sample values is still good practice.</p>`}</div>
    </div>
    ${rec.summary ? `<div class="ai"><b>AI review:</b> ${esc(rec.summary)}${rec.transformation ? `<br><b>Load rule:</b> <code>${esc(rec.transformation)}</code>` : ""}</div>` : ""}
    ${(r.warnings || []).map(w => `<div class="warnbox"><b>From your documents:</b> ${esc(w.snippet || w.summary)} <span class="muted">(${esc(w.source)})</span></div>`).join("")}
    ${canDecide ? `<div class="actions"><button class="primary" data-decide="approved" data-rank="1">Approve this mapping</button><button data-decide="rejected" data-rank="1">Reject</button><button class="ghost" data-decide="needs_research" data-rank="1">Needs research</button></div>` : ""}
    <details class="trace" style="margin-top:14px"><summary>How we found this</summary><ol class="steps">${r.trace.map(s => `<li><b>${esc(s.step)}</b><span class="muted small">${esc(s.detail)}</span></li>`).join("")}</ol></details>
  </div>`;
  const cands = r.candidates.map(c => `
    <div class="cand">
      <div class="cand-h"><div class="mono"><b>#${c.rank}</b> ${esc(sourceName(c))}</div><div><span class="pill" style="color:var(--${c.band});background:var(--${c.band}-bg)">${c.band}</span> <b>${c.score.toFixed(0)}</b></div></div>
      <div class="bar"><span style="width:${Math.min(100, c.score)}%"></span></div>
      <div class="small muted">${describe(c.source_column || c.source_table)}${(c.source_column || c.source_table).description ? " — " + esc((c.source_column || c.source_table).description) : ""}</div>
      ${c.llm ? `<div class="ai small"><b>AI:</b> ${esc(c.llm.verdict.replace("_", " "))} (${c.llm.confidence}) — ${esc(c.llm.rationale)}</div>` : ""}
      <details class="more" style="margin-top:6px"><summary>Details</summary>
        <ul class="list small">${c.reasons.filter(x => !c.evidence.some(e => e.summary === x)).map(x => `<li>${esc(x)}</li>`).join("")}${c.issues.map(x => `<li class="err">${esc(x)}</li>`).join("")}</ul>
        ${c.evidence.map(e => `<div class="ev ${e.strength > 0 ? "pos" : "neg"}"><b>${esc(e.kind.toUpperCase())}</b> · ${esc(e.summary)} <span class="muted">(${esc(e.source)})</span>${e.snippet ? `<q>${esc(e.snippet)}</q>` : ""}</div>`).join("")}
      </details>
      ${c.rank > 1 && can("reviewer") ? `<div class="actions" style="margin-top:8px"><button class="sm" data-decide="approved" data-rank="${c.rank}">Approve instead</button><button class="sm ghost" data-decide="rejected" data-rank="${c.rank}">Reject</button></div>` : ""}
    </div>`).join("");
  const ctx = r.context.length ? r.context.map(c => `<div class="ctx"><b>${esc(c.title)}</b><div class="muted small">${esc(c.kind)} · relevance ${(c.score * 100).toFixed(0)}%</div><pre>${esc(c.text)}</pre></div>`).join("") : `<p class="muted small">No related passages. Add S2T sheets, Slack exports or notes in Project setup to strengthen recommendations.</p>`;
  $("#findOut").innerHTML = `<div class="layout"><div>${decision}<div class="card"><h2>All candidates</h2>${cands || '<div class="empty">No candidates.</div>'}</div></div><aside class="card"><h2>Related team knowledge</h2>${ctx}</aside></div>`;
}

/* ---------------- decisions ---------------- */
let pending = null;
$("#findOut").addEventListener("click", e => {
  const b = e.target.closest("[data-decide]"); if (!b || !S.result) return;
  const c = S.result.candidates.find(x => x.rank === +b.dataset.rank);
  pending = { decision: b.dataset.decide, c };
  $("#dlgTitle").textContent = { approved: "Approve mapping", rejected: "Reject mapping", needs_research: "Mark as needs research" }[pending.decision];
  const t = S.result.target;
  $("#dlgPair").textContent = `${t.table.name}${t.column ? "." + t.column.name : ""}  ←  ${sourceName(c)}`;
  $("#whoWrap").classList.toggle("hide", !!S.config.user);
  $("#who").value = store.get("reviewer") || ""; $("#who").required = !S.config.user; $("#why").value = "";
  $("#decisionDlg").showModal();
});
$("#decisionDlg").addEventListener("close", async () => {
  if ($("#decisionDlg").returnValue !== "ok" || !pending) return;
  if (!S.config.user) store.set("reviewer", $("#who").value);
  const t = S.result.target, c = pending.c;
  try {
    await api(P("/feedback"), { method: "POST", body: JSON.stringify({ target_table: t.table.id, target_column: t.column ? t.column.name : null, source_table: c.source_table.id, source_column: c.source_column ? c.source_column.name : null, decision: pending.decision, reviewer: $("#who").value, note: $("#why").value, confidence: c.score }) });
    toast("Decision saved."); $("#findForm").requestSubmit();
  } catch (err) { toast(err.message); }
});

async function loadReviews() {
  if (!S.project?.ready) { $("#reviewOut").innerHTML = `<div class="empty">Finish project setup first.</div>`; return; }
  const rows = await api(P("/feedback"));
  const latest = {}; rows.slice().reverse().forEach(r => latest[[r.target_table, r.target_column, r.source_table, r.source_column].join("|")] = r.decision);
  const n = d => Object.values(latest).filter(x => x === d).length;
  $("#decisionKpis").innerHTML = [["Approved", n("approved")], ["Rejected", n("rejected")], ["Needs research", n("needs_research")]].map(([k, v]) => `<div class="kpi"><b>${v}</b>${k}</div>`).join("");
  $("#approvedCsv").href = P("/approved.csv");
  $("#reviewOut").innerHTML = rows.length ? `<table class="grid"><thead><tr><th>When</th><th>Target</th><th>Source</th><th>Decision</th><th>By</th><th>Note</th></tr></thead><tbody>${rows.map(r => `<tr><td class="muted">${esc(r.created_at.slice(0, 16).replace("T", " "))}</td><td class="mono">${esc(r.target_table.split(":").pop())}${r.target_column ? "." + esc(r.target_column) : ""}</td><td class="mono">${esc(r.source_table.split(":").pop())}${r.source_column ? "." + esc(r.source_column) : ""}</td><td><span class="pill" style="color:var(--${r.decision === "approved" ? "use" : r.decision === "rejected" ? "research" : "no_source"});background:var(--${r.decision === "approved" ? "use" : r.decision === "rejected" ? "research" : "no_source"}-bg)">${esc(r.decision.replace("_", " "))}</span></td><td>${esc(r.reviewer)}</td><td class="muted">${esc(r.note)}</td></tr>`).join("")}</tbody></table>` : `<div class="empty">No decisions yet. Approve or reject recommendations on the Find a source page.</div>`;
}

/* ---------------- bulk ---------------- */
function bulkTable(rows, title, csvHref, counts, errors = []) {
  const pill = d => { const k = { "Use this source": "use", "Likely source, confirm before using": "review", "Possible source, needs research": "research" }[d] || "no_source"; return `<span class="pill" style="color:var(--${k});background:var(--${k}-bg)">${esc({ use: "Use", review: "Confirm", research: "Research", no_source: "No source" }[k])}</span>`; };
  return `<div class="card"><div class="row" style="margin-bottom:6px"><h2 style="margin:0">${title}</h2><span class="spacer"></span><a class="btn sm primary" href="${csvHref}">Download spreadsheet (CSV)</a></div>
    <div class="kpis">${Object.entries(counts).map(([k, v]) => `<div class="kpi"><b>${v}</b>${esc(k)}</div>`).join("")}</div>
    ${errors.length ? `<div class="warnbox">${errors.length} row(s) skipped: ${errors.slice(0, 5).map(e => esc(`${e.table}${e.column ? "." + e.column : ""} (${e.error})`)).join("; ")}</div>` : ""}
    <div class="scroll"><table class="grid"><thead><tr><th>Target</th><th>Recommended source</th><th>Confidence</th><th>Decision</th><th>Check before using</th><th></th></tr></thead><tbody>${rows.map(r => `<tr>
      <td class="mono">${esc(r.target_table.split(".").pop())}.<b>${esc(r.target_column)}</b><div class="muted small">${esc(r.target_datatype)}</div></td>
      <td class="mono">${r.suggested_source_table ? esc(r.suggested_source_table.split(".").pop()) + ".<b>" + esc(r.suggested_source_column) + "</b>" : "—"}<div class="muted small">${esc(r.source_business_name)}</div></td>
      <td class="num">${Math.round(r.confidence)}</td><td>${pill(r.decision)}</td>
      <td class="small muted" style="min-width:220px">${esc(r.checks_before_use.split(" | ")[0] || "")}</td>
      <td><button class="sm" data-open-t="${esc(r.target_table)}" data-open-c="${esc(r.target_column)}">Open</button></td></tr>`).join("")}</tbody></table></div></div>`;
}
$("#bulkOut").addEventListener("click", e => {
  const b = e.target.closest("[data-open-t]"); if (!b) return;
  $("#tTable").value = b.dataset.openT; $("#tColumn").value = b.dataset.openC; location.hash = "#find"; $("#findForm").requestSubmit();
});
$("#mapBtn").addEventListener("click", async () => {
  if (!$("#mapTable").value) { $("#mapTable").focus(); return; }
  busy($("#bulkOut"), "Mapping every column…");
  try {
    const r = await api(P("/map-table"), { method: "POST", body: JSON.stringify({ table: $("#mapTable").value }) });
    const rows = r.columns.map(c => { const top = c.advice.decision !== "no_source" ? c.candidates[0] : null; return { target_table: c.target.table.name, target_column: c.target.column.name, target_datatype: c.target.column.data_type || "", decision: c.advice.label, confidence: c.recommendation.confidence, suggested_source_table: top ? top.source_table.name : "", suggested_source_column: top ? top.source_column.name : "", source_business_name: top ? top.source_column.logical_name || "" : "", checks_before_use: c.advice.checks.join(" | ") }; });
    const counts = {}; rows.forEach(x => counts[x.decision] = (counts[x.decision] || 0) + 1);
    $("#bulkOut").innerHTML = bulkTable(rows, `${esc(r.target.name)} ← ${esc(r.table.candidates[0]?.source_table.name || "no table match")}`, P(`/map-table.csv?table=${encodeURIComponent(r.target.id)}`), counts);
  } catch (err) { $("#bulkOut").innerHTML = `<div class="card err">${esc(err.message)}</div>`; }
});
async function runBulk(file) {
  if (!file) return;
  busy($("#bulkOut"), `Matching fields from ${file.name}…`);
  const fd = new FormData(); fd.append("file", file); fd.append("rerank", $("#bulkAi").checked);
  try {
    const r = await api(P("/bulk"), { method: "POST", body: fd });
    $("#bulkOut").innerHTML = bulkTable(r.rows, `${r.rows.length} fields from ${esc(file.name)}`, P(`/exports/${r.export}.csv`), r.counts, r.errors);
  } catch (err) { $("#bulkOut").innerHTML = `<div class="card err">${esc(err.message)}</div>`; }
}
$("#bulkFile").addEventListener("change", e => runBulk(e.target.files[0]));
function dropzone(el, onFile) {
  el.addEventListener("dragover", e => { e.preventDefault(); el.classList.add("over"); });
  el.addEventListener("dragleave", () => el.classList.remove("over"));
  el.addEventListener("drop", e => { e.preventDefault(); el.classList.remove("over"); onFile(e.dataTransfer.files[0]); });
}
dropzone($("#bulkDrop"), runBulk);
$("#templateLink").addEventListener("click", e => {
  e.preventDefault();
  const blob = new Blob(["target_table,target_column\nmy_catalog.sales.orders,order_total_amount\nmy_catalog.sales.orders,\n"], { type: "text/csv" });
  const a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = "bulk_mapping_template.csv"; a.click();
});

/* ---------------- setup ---------------- */
function metaCard(side, n, title, blurb) {
  const p = S.project || {}, rep = p[`${side}_report`];
  return `<h2><span class="step-n ${rep ? "done" : ""}">${n}</span>${title}</h2><p class="muted small" style="margin-top:0">${blurb}</p>
    ${rep ? `<div class="stat"><span><b>${rep.tables}</b> table${rep.tables === 1 ? "" : "s"}</span><span><b>${rep.columns}</b> column${rep.columns === 1 ? "" : "s"}</span><span><b>${rep.with_description}%</b> described</span></div>
      <div class="muted small" style="margin-top:4px">${esc(rep.file)} · ${esc((rep.platforms || []).join(", "))} · ${esc((rep.uploaded_at || "").slice(0, 10))}</div>
      ${rep.tips?.length ? `<ul class="tips">${rep.tips.map(t => `<li>${esc(t)}</li>`).join("")}</ul>` : ""}` : ""}
    ${!can("owner") ? `<p class="muted small">Only project owners can replace metadata.</p>` : `<div class="row" style="margin-top:12px"><label for="${side}Platform" class="hide">Platform</label><select id="${side}Platform" style="width:auto"><option value="SNOWFLAKE">Snowflake</option><option value="DATABRICKS">Databricks</option></select><span class="muted small">default platform</span></div>
    <div class="drop" data-side="${side}">${rep ? "Replace: drop" : "Drop"} a CSV or Excel file here or <label for="${side}File" style="display:inline;color:var(--accent);cursor:pointer;font-size:inherit">browse</label><input type="file" id="${side}File" accept=".csv,.xlsx" class="hide"></div>
    <div class="small" id="${side}Msg"></div>`}`;
}
function renderSetup() {
  const p = S.project;
  if (!p) {
    $("#setupTitle").textContent = "Create your first project";
    $("#setupLead").textContent = "Select New in the top bar to create a project, then upload metadata.";
    ["#srcCard", "#tgtCard", "#docCard"].forEach(s => $(s).innerHTML = ""); return;
  }
  $("#setupTitle").textContent = p.name;
  $("#setupLead").innerHTML = esc((p.description ? p.description + " " : "") + (p.ready ? "This project is ready. Replace files at any time; changes apply immediately." : "Upload metadata for both organizations to start matching."))
    + (p.sample ? ` <a href="/api/samples/${encodeURIComponent(p.sample)}.zip" download>Download this sample's files</a>.` : "");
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
  if (can("reviewer")) {
    $("#docFile").addEventListener("change", e => uploadDoc(e.target.files[0]));
    dropzone(document.querySelector(".drop[data-side=docs]"), uploadDoc);
  }
  renderSharing();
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
  try { const r = await api(P(`/metadata/${side}`), { method: "POST", body: fd }); S.project = await api(P("")); renderSetup(); toast(`Loaded ${plural(r.tables, "table")} and ${plural(r.columns, "column")}.`); }
  catch (err) { $(`#${side}Msg`).innerHTML = `<span class="err">${esc(err.message)}</span>`; }
}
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
  } catch (err) {
    $("#findOut").innerHTML = err.status === 401
      ? `<div class="card err">Please sign in. This server only accepts requests through your organization's sign-in.</div>`
      : `<div class="card err">Could not reach the server: ${esc(err.message)}</div>`;
  }
})();
