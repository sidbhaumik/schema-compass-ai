// The walkthrough: one entry per scene, with its narration and the steps that set up and capture it.
// Scenes marked `card` are title or summary slides and aren't counted as steps.
import { execFileSync } from "node:child_process";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

export const TITLE = "Schema Compass walkthrough";
export const VIEW = { width: 1280, height: 720, scale: 1.5 };  // 1920 x 1080 video

const state = { pid: "" };
const P = path => `/api/projects/${state.pid}${path}`;
const RETURNS = "lumen.sales.returns";
const closeDialogs = s => s.eval(`document.querySelectorAll("dialog[open]").forEach(d => d.close()); await __demo.sleep(300);`);
const nav = (s, view) => s.eval(`location.hash = "#${view}"; await __demo.sleep(900); scrollTo(0, 0);`);

const CARD_CSS = `
  *{box-sizing:border-box} body{margin:0;height:100vh;display:flex;align-items:center;justify-content:center;
  font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;background:radial-gradient(circle at 20% 20%,#2f5d4a,#16271f 70%);color:#fff}
  .wrap{max-width:980px;padding:40px} .brand{display:flex;align-items:center;gap:14px;font-size:22px;opacity:.85;margin-bottom:26px}
  .dot{width:30px;height:30px;border-radius:50%;background:#9bd3b5;box-shadow:inset -6px -6px 0 #5aa784}
  h1{font-size:54px;line-height:1.1;margin:0 0 18px;letter-spacing:-.02em} p{font-size:23px;line-height:1.5;opacity:.9;margin:0 0 14px}
  ul{font-size:22px;line-height:1.55;padding-left:26px;margin:10px 0 0} li{margin:4px 0} code,.term{font-family:ui-monospace,Menlo,monospace}
  .term{background:#0d1713;border:1px solid #2c4a3c;border-radius:12px;padding:16px 20px;font-size:18px;line-height:1.6;margin-top:18px;color:#cfe9dc}
  .grid{display:grid;grid-template-columns:1fr 1fr;gap:18px;margin-top:22px} .tile{background:rgba(255,255,255,.07);border:1px solid rgba(255,255,255,.14);border-radius:14px;padding:16px 18px}
  .tile b{display:block;font-size:20px;margin-bottom:6px} .tile span{font-size:17px;opacity:.85;line-height:1.45} .muted{opacity:.7}`;
const escHtml = t => t.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

/** The real dbt export of one table: its file list and the start of the model and schema.yml. */
async function dbtFiles(s, table) {
  const dir = mkdtempSync(join(tmpdir(), "sc-demo-dbt-")), zip = join(dir, "dbt.zip");
  try {
    writeFileSync(zip, await s.bytes(P(`/dbt.zip?table=${encodeURIComponent(table)}`)));
    const names = execFileSync("unzip", ["-Z1", zip]).toString().trim().split("\n").filter(n => !n.endsWith("/"));
    const read = name => execFileSync("unzip", ["-p", zip, name]).toString();
    const model = names.find(n => /models\/schema_compass\/(?!sources|schema).*\.sql$/.test(n));
    const schema = names.find(n => n.endsWith("models/schema_compass/schema.yml"));
    return { names, model: read(model), schema: read(schema) };
  } finally { rmSync(dir, { recursive: true, force: true }); }
}
const excerpt = (text, start, lines) => { const all = text.split("\n"); const i = Math.max(0, all.findIndex(l => l.includes(start))); return all.slice(i, i + lines).join("\n"); };

const card = body =>`<!doctype html><html><head><meta charset="utf-8"><style>${CARD_CSS}</style></head><body><div class="wrap">
  <div class="brand"><span class="dot"></span>Schema Compass</div>${body}</div></body></html>`;

async function seed(s) {
  // The team's work so far on the returns table and a few order fields, so the later views have content.
  const approve = (table, column, source_table, source_column, extra = {}) =>
    s.api(P("/feedback"), { target_table: table, target_column: column, source_table, source_column, decision: "approved", reviewer: "Ana", ...extra });
  for (const [column, src, extra] of [["return_id", "RTN_ID"], ["order_id", "ORD_NBR"], ["product_id", "SKU_ID"], ["return_quantity", "RTN_QTY"],
    ["return_reason", "RTN_RSN_CD", { mapping_type: "lookup", note: "Codes agreed with the returns team" }], ["refund_amount", "RFND_AMT"], ["return_date", "RTN_DT"]]) {
    await approve(RETURNS, column, "SRC_DW.SALES.RTN_TXN", src, extra);
  }
  await s.api(P("/value-map"), { target_table: RETURNS, target_column: "return_reason", author: "Ana", default_kind: "value", default_value: "Other",
    entries: [{ source: "DMG", target: "Damaged" }, { source: "WRG", target: "Wrong item" }, { source: "LATE", target: "Arrived late" }, { source: "SIZE", target: "Wrong size" }] }, "PUT");
  await s.upload(P("/profiles/source"), {}, { name: "returns_profile.csv", text:
    "table_name,column_name,row_count,null_pct,distinct_count,min_value,max_value,sample_values\n" +
    "RTN_TXN,RTN_ID,184220,0,184220,1,184220,\nRTN_TXN,RFND_AMT,184220,0.4,9120,0.00,4899.00,\nRTN_TXN,RTN_RSN_CD,184220,0,5,,,DMG|WRG|LATE|SIZE|OTH\n" });
  await s.api(P("/quality-rules"), { target_table: RETURNS, target_column: "return_id", required: true, unique: true, author: "Ana" }, "PUT");
  await s.api(P("/quality-rules"), { target_table: RETURNS, target_column: "refund_amount", min: "0", max: "10000", author: "Ana", note: "Refunds above 10,000 need manual review" }, "PUT");
  await s.api(P("/table-rules"), { target_table: RETURNS, driving_table: "SRC_DW.SALES.RTN_TXN", driving_alias: "r", author: "Ravi",
    joins: [{ table: "SRC_DW.SALES.ORD_HDR", alias: "o", type: "inner", on: "o.ORD_NBR = r.ORD_NBR" }],
    filters: "r.RTN_DT >= '2016-01-01'", key_columns: ["return_id"], dedup_order: "r.UPD_TS DESC", grain: "One returned order line",
    notes: "Only returns on orders that made it into the backfill." }, "PUT");
  for (const [column, src] of [["order_id", "ORD_NBR"], ["customer_id", "CUST_NBR"], ["order_date", "ORD_DT"]]) {
    await approve("lumen.sales.orders", column, "SRC_DW.SALES.ORD_HDR", src).catch(() => {});
  }
  await s.api(P("/assign"), { target_table: "lumen.sales.orders", target_column: "order_status", assignee: "Ravi", by: "Ana" }).catch(() => {});
  await s.api(P("/comments"), { target_table: "lumen.sales.orders", target_column: "order_status", author: "Ana",
    body: "Two status columns in ORD_HDR. Which one does finance use?" }).catch(() => {});
}

export const SCENES = [
  {
    id: "title", title: "Introduction", card: true,
    narration: "Schema Compass helps data and business analysts find the source for every field in a new target system, and turn those decisions into a signed-off source to target specification. This walkthrough uses the built-in retail sample, then shows how to adapt it to your own migration.",
    async run(s) {
      await s.html(card(`<h1>Find the source for every target field.</h1><p>Match fields with evidence, record decisions as a team, and hand over a signed-off source-to-target spec with draft load SQL.</p>
        <p class="muted" style="margin-top:28px">A walkthrough for data and business analysts · about 6 minutes</p>`));
      await s.shot("");
    },
  },
  {
    id: "project", title: "Projects and samples",
    narration: "Everything lives in a project: one source and one target metadata set, the reference documents your team already has, and the decisions you make. Start from a sample, such as retail, a clinic network, people analytics or SaaS product analytics, or start empty with your own metadata.",
    async run(s) {
      await s.go("/");
      await s.click("#newProjectBtn");
      await s.shot("Create a project from a sample, or start empty", { highlight: ["#sampleList"] });
      await s.click('[data-sample="retail-acquisition"]');
      await s.wait(1500);
      state.pid = (await s.api("/api/projects"))[0].id;
      await nav(s, "setup");
      await s.shot("The retail sample: an acquired retailer's warehouse mapped to new data products", { weight: 1 });
    },
  },
  {
    id: "find", title: "Find a source",
    narration: "On Find a source, pick a target table and, optionally, a column. Schema Compass reads the target's definition, searches every source table and column, and ranks the candidates using names, business names, descriptions and data types, plus evidence from your documents.",
    async run(s) {
      await nav(s, "find");
      await s.shot("Pick a target table, and optionally a column", { highlight: ["#findForm"] });
      await s.click("#examples button :: orders");
      await s.wait(1500);
      await s.scroll("#findOut", "start");
      await s.shot("Candidates ranked for lumen.sales.orders", { weight: 1.4 });
    },
  },
  {
    id: "evidence", title: "Evidence",
    narration: "Each candidate comes with a confidence label and the evidence behind it. Here, the legacy order table looks almost identical, but a note says it's deprecated, so it drops below the current one. Evidence can come from earlier S2T sheets, Slack threads, notes and data dictionaries.",
    async run(s) {
      await s.scroll("#findOut .decision", "start");
      await s.shot("The reasons, and the team knowledge behind them", { highlight: ["#findOut .decision .cols2", "#findOut aside.card"] });
      await s.scroll("#findOut .cand-h :: ORD_HDR_LGCY", "center");
      await s.shot("A deprecated look-alike is demoted", { highlight: ["#findOut .cand-h :: ORD_HDR_LGCY"] });
    },
  },
  {
    id: "decide", title: "Record a decision",
    narration: "For a single field, like the order total, the top candidate was confirmed in Slack. When you agree, record the decision: choose how it maps, add a load rule if it needs one, and note what confirmed it. If nothing fits, mark it as needing research, or as having no source.",
    async run(s) {
      await s.click("#examples button :: order_total_amount");
      await s.wait(1500);
      await s.scroll("#findOut", "start");
      await s.shot("TOT_AMT is the top match, confirmed in Slack", { highlight: ['[data-decide="approved"][data-rank="1"]'] });
      await s.click('[data-decide="approved"][data-rank="1"]');
      await s.type("#who", "Ana");
      await s.eval(`const m = document.getElementById("mapType"); const o = [...m.options].find(x => /direct/i.test(x.textContent)); if (o) { m.value = o.value; m.dispatchEvent(new Event("change", {bubbles: true})); } await __demo.sleep(300);`);
      await s.type("#why", "Confirmed by the finance team in #order-migration");
      await s.shot("Record how it maps and what confirmed it", { weight: 1.2 });
      await s.click("#dlgOk");
      await s.wait(800);
      await s.scroll("#findOut .recorded", "center");
      await s.shot("The decision is on record, with who made it and when", { highlight: ["#findOut .recorded"] });
    },
  },
  {
    id: "bulk", title: "Bulk mapping",
    narration: "To move faster, Bulk mapping matches every field of a table at once, or a list of fields you upload. Approve the clear matches in one pass, and spend your time on the hard ones.",
    async setup(s) { await seed(s); },
    async run(s) {
      await nav(s, "bulk");
      await s.type("#mapTable", "lumen.sales.order_items");
      await s.click("#mapBtn");
      await s.wait(2500);
      await s.eval(`document.activeElement?.blur(); document.querySelectorAll('[role="listbox"], .suggest, .ta-list').forEach(e => e.remove()); scrollTo(0, 0); await __demo.sleep(300);`);
      await s.shot("Every field of a table matched at once", { highlight: ["[data-approve-all]"] });
    },
  },
  {
    id: "sources", title: "Browse the source",
    narration: "Sources lets you browse the source system, and see which tables and columns no decision uses yet, so nothing important gets left behind.",
    async run(s) {
      await nav(s, "sources");
      await s.wait(800);
      await s.shot("Browse source tables and spot unused columns");
    },
  },
  {
    id: "progress", title: "Track progress",
    narration: "Decisions tracks progress table by table. Open a table to see each field's status and source. Assign fields to teammates, discuss them in comments, and work through open fields one by one in a review queue.",
    async run(s) {
      await nav(s, "reviews");
      await s.shot("Progress for every target table", { highlight: ["#progressOut"] });
      await s.click(`[data-progress="${RETURNS}"]`);
      await s.wait(1200);
      await s.scroll("#tableProgress .grid", "center");
      await s.shot("Every field of lumen.sales.returns, with its status and source", { weight: 1.3 });
    },
  },
  {
    id: "values", title: "Value mappings",
    narration: "Where codes need translating, add a value mapping: each source value and the target value it becomes, and what happens to anything else. Paste two columns from a spreadsheet, upload a file, or start from example values in a column profile.",
    async run(s) {
      await s.click('#tableProgress [data-values-c="return_reason"]');
      await s.shot("Source codes and the target values they become", { highlight: ["#valuesRows"] });
      await closeDialogs(s);
    },
  },
  {
    id: "quality", title: "Data quality rules",
    narration: "Data quality rules capture the acceptance criteria for each field: required, unique, allowed values, a pattern, a range or a maximum length. A column profile and the value mapping suggest rules to start from.",
    async run(s) {
      await s.click('#tableProgress [data-quality-c="refund_amount"]');
      await s.shot("Acceptance criteria for refund_amount", { highlight: ["#qRangeRow"] });
      await closeDialogs(s);
    },
  },
  {
    id: "tablerules", title: "Table rules",
    narration: "Table rules describe how the table loads: which source table drives it, the joins and filters, the key, and which row to keep when there are duplicates.",
    async run(s) {
      await s.scroll("#rulesBox", "center");
      await s.shot("How the table loads, in one place", { highlight: ["#rulesBox"] });
      await s.click("#rulesBox [data-edit-rules]");
      await s.shot("Driving table, joins, filters, key and duplicates");
      await closeDialogs(s);
    },
  },
  {
    id: "sql", title: "Draft load SQL",
    narration: "Draft SQL turns all of it into a load query in Snowflake or Databricks SQL. Value mappings become case expressions, and checks follow for row counts, duplicate keys, unlisted codes and every data quality rule. It's a draft for engineers to review, and lines marked to do still need an answer.",
    async run(s) {
      await s.click("#rulesBox [data-load-sql]");
      await s.wait(800);
      await s.shot("A draft load query, written from the decisions", { highlight: ["#sqlText"] });
      await s.eval(`const t = document.getElementById("sqlText"); const i = t.value.indexOf("CASE"); t.scrollTop = Math.max(0, t.value.slice(0, i).split("\\n").length - 4) * 19; await __demo.sleep(300);`);
      await s.shot("Value mappings become CASE expressions");
      await s.eval(`const t = document.getElementById("sqlText"); const i = t.value.indexOf("SUM(CASE"); t.scrollTop = Math.max(0, t.value.slice(0, i).split("\\n").length - 4) * 19; await __demo.sleep(300);`);
      await s.shot("Every data quality rule becomes a count that should be 0");
      await closeDialogs(s);
    },
  },
  {
    id: "signoff", title: "Sign-off",
    narration: "When the table is complete, an owner signs it off. Each sign-off freezes a numbered version. If anything changes afterwards, Schema Compass flags the table and lists exactly which fields changed, so everyone knows whether the agreed specification still holds.",
    async run(s) {
      await s.scroll("#signoffBox", "center");
      await s.eval(`const f = document.querySelector("#signoffForm input"); if (f) { f.value = "Mei"; f.dispatchEvent(new Event("input", {bubbles: true})); }`);
      await s.shot("All fields decided: ready to sign off", { highlight: ["#signoffBox"] });
      await s.click("#signoffForm button");
      await s.wait(1200);
      await s.scroll("#signoffBox", "center");
      await s.shot("Version 1 is frozen, with an Excel copy", { highlight: ["#signoffBox"] });
    },
  },
  {
    id: "export", title: "Export the spec",
    narration: "Download the approved mappings as an S2T Excel workbook, with tabs for table rules, value mappings and data quality rules, or as CSV. Upload it into the next project or wave, and it becomes evidence there too.",
    async run(s) {
      await s.eval(`scrollTo(0, 0); await __demo.sleep(300);`);
      await s.scroll("#approvedXlsx", "center");
      await s.shot("The S2T workbook: mappings, table rules, value mappings, quality rules", { highlight: ["#approvedXlsx", "#approvedCsv"] });
    },
  },
  {
    id: "dbt", title: "Hand over to dbt",
    narration: "If your engineers use dbt, download the work as a dbt project instead: every approved table at once, or one table from its table rules. Each table becomes a model, built like the draft SQL but reading through dbt sources, and the data quality rules become tests in the schema file.",
    async run(s) {
      await s.shot("dbt project: every approved table, ready for engineers", { highlight: ["#dbtZip"] });
      const { names, model, schema } = await dbtFiles(s, RETURNS);
      const tree = names.map(n => n.replace(/^schema_compass_dbt\//, "")).filter(n => /^(models|macros)\//.test(n) || n === "dbt_project.yml");
      await s.html(card(`<h1 style="font-size:40px;margin-bottom:10px">The returns table as a dbt model</h1>
        <p class="muted" style="font-size:18px;margin:0">${tree.map(n => `<code>${escHtml(n)}</code>`).join(" · ")}</p>
        <div class="grid" style="grid-template-columns:1.15fr 1fr;gap:16px">
          <pre class="term" style="font-size:13px;line-height:1.5;margin:0;overflow:hidden;white-space:pre">${escHtml(excerpt(model, "SELECT", 7) + "\n    …\n" + excerpt(model, "source(", 10))}</pre>
          <pre class="term" style="font-size:13px;line-height:1.5;margin:0;overflow:hidden;white-space:pre">${escHtml(excerpt(schema, "version:", 18))}</pre>
        </div>`).replace('max-width:980px', 'max-width:1180px'));
      await s.shot("The load query reads through source(); quality rules become tests", { weight: 1.6 });
    },
  },
  {
    id: "checks", title: "Data checks",
    narration: "Once engineers have loaded the table in Databricks, check it from the same page. Run checks counts how many rows break each quality rule, and whether the key repeats. In this made-up data, two hundred and twelve refunds are above the ten thousand limit, and every other rule passes. Only counts come back, never rows, and you can see the exact query it runs.",
    async run(s) {
      await s.go("/");
      await nav(s, "reviews");
      await s.click(`[data-progress="${RETURNS}"]`);
      await s.wait(1200);
      await s.scroll("#checksBox", "center");
      await s.shot("After the load: run the quality rules on the loaded table", { highlight: ["#checksBox [data-run-checks]"], weight: 1.1 });
      await s.click("#checksBox [data-run-checks]");
      await s.wait(3500);  // the result, once its toast has gone
      await s.eval(`document.querySelectorAll("#checksBox details").forEach(d => { if (/pass/.test(d.querySelector("summary").textContent)) d.open = true; });`);
      await s.scroll("#checksBox", "center");
      await s.shot("212 refunds break the 10,000 limit (made-up data)", { highlight: ["#checksBox"], weight: 1.6 });
      await s.eval(`document.querySelectorAll("#checksBox details").forEach(d => { d.open = /query/.test(d.querySelector("summary").textContent); });`);
      await s.scroll("#checksBox", "center");
      await s.shot("Only counts come back, and the query is there to read", { highlight: ["#checksBox pre"] });
    },
  },
  {
    // Before notifications: a refresh can flag decisions to recheck, which would post to the channel.
    id: "unity", title: "Import from Unity Catalog",
    narration: "Tables change while you work, so keep the metadata current. If your tables are in Databricks, a project owner can import it straight from Unity Catalog, with no export. Pick a catalog and its schemas, and keep the rest of the project as it is. Later, Refresh reads the same schemas again. Here, one column has a new data type, so the decision that used it is flagged to recheck.",
    async run(s) {
      await s.go("/");
      await nav(s, "setup");
      await s.shot("Bring in metadata straight from Databricks, with no export", { highlight: ['[data-unity="target"]'], weight: 1.2 });
      await s.click('[data-unity="target"]');
      await s.wait(600);
      await s.type("#unityCatalog", "lumen");
      await s.wait(600);
      await s.click('#unitySchemas [data-schema][value="sales"]');
      await s.click('[name="unityMode"][value="keep"]');
      await s.shot("Pick a catalog and its schemas, and keep the rest", { highlight: ["#unitySchemas", "#unityMode"], weight: 1.4 });
      await s.click("#unityGo");
      await s.wait(4000);  // the result, once its toast has gone
      await s.click('[data-unity-refresh="target"]');
      await s.wait(1500);
      await s.scroll("#tgtCard", "start");
      await s.shot("Refresh says what changed, and which decisions to recheck", { highlight: ["#targetMsg"], weight: 1.7 });
    },
  },
  {
    id: "notify", title: "Notifications",
    narration: "So nobody has to keep checking the app, a project owner can connect a Slack or Microsoft Teams channel. The channel hears when fields are assigned, discussed or signed off, and each message links straight to the field and its discussion. With a mail server set up, people also get an email when a field is assigned to them.",
    async run(s) {
      // A placeholder webhook. Nothing after this scene assigns, comments or signs off, so nothing is posted to it.
      await s.api(P("/notifications"), { webhook: "https://hooks.slack.com/services/T0DEMO/B0DEMO/demo0000000000000000c0de", events: ["assigned", "comment", "signoff", "recheck"], email: false }, "PUT");
      await s.go("/");
      await nav(s, "setup");
      await s.scroll("#notifyCard", "start");
      await s.shot("Post assignments, comments and sign-offs to a team channel", { highlight: ["#notifyCard"], weight: 1.2 });
      await s.eval(`location.hash = "#find?project=${state.pid}&table=lumen.sales.orders&column=order_status"; await __demo.sleep(2200);`);
      await s.scroll("#discussion", "center");
      await s.shot("Each message's link opens the field and its discussion", { highlight: ["#discussion"] });
    },
  },
  {
    id: "adapt", title: "Adapt it to your migration",
    narration: "To use it on your own migration, open Project setup. Upload source and target metadata as CSV, from a Snowflake export, or import it from Unity Catalog. Then add what your team already knows: a glossary of words that differ between the two systems, earlier S2T sheets, Slack exports and notes, and column profiles. Good descriptions and a short glossary make the biggest difference.",
    async run(s) {
      await nav(s, "setup");
      await s.shot("Add source and target metadata: CSV, Snowflake export or Unity Catalog", { highlight: ["#srcCard", "#tgtCard"], weight: 1.2 });
      await s.shot("Add a glossary, earlier S2T sheets, Slack exports and notes", { highlight: ["#docCard"], weight: 1.2 });
      await s.scroll("#profileCard", "start");
      await s.shot("Column profiles add null shares, distinct counts and example values", { highlight: ["#profileCard"], weight: 1 });
    },
  },
  {
    // Last of the app scenes: it ends with a second copy of the project, deleted.
    id: "backup", title: "Back up and restore",
    narration: "Your team's decisions are worth keeping safe. Download backup saves the whole project as one file: metadata, documents, decisions, comments, rules and sign-offs. To restore it, select New and choose the file. You get a new project with all of that in it, on the same server or another one, so it's also how to move from your own machine to a team server. And if a project is deleted by mistake, an owner can bring it back.",
    async run(s) {
      await s.go("/");
      await nav(s, "setup");
      await s.scroll("#backupCard", "center");
      await s.shot("One file with everything the team has recorded", { highlight: ["#backupCard"], weight: 1.4 });
      await s.click("#newProjectBtn");
      await s.scroll('label[for="backupFile"]', "center");
      await s.shot("Restore it as a new project, here or on another server", { highlight: ['label[for="backupFile"]'], weight: 1 });
      // The app's own download goes back in through its own file picker.
      const before = (await s.api("/api/projects")).length;
      await s.eval(`const blob = await (await fetch(document.querySelector("#backupLink").href)).blob(); const files = new DataTransfer();
        files.items.add(new File([blob], "retail-acquisition-backup.zip")); const input = document.querySelector("#backupFile");
        input.files = files.files; input.dispatchEvent(new Event("change")); await __demo.sleep(5000);`);  // until its toast has gone
      if ((await s.api("/api/projects")).length !== before + 1) throw new Error("The backup wasn't restored.");
      await nav(s, "reviews");
      await s.scroll(`#progressOut tr :: ${RETURNS}`, "center");
      await s.shot("The restored project, with its decisions and sign-offs", { highlight: ["#progressOut tr :: lumen.sales.orders", `#progressOut tr :: ${RETURNS}`], weight: 1.3 });
      await nav(s, "setup");
      await s.eval(`window.confirm = () => true; document.querySelector("#deleteProject").click(); await __demo.sleep(5000); document.querySelector("#deletedCard details").open = true;`);
      await s.scroll("#deletedCard", "center");
      await s.shot("Deleted by mistake? An owner can bring it back", { highlight: ["#deletedCard"], weight: 1 });
    },
  },
  {
    id: "measure", title: "Measure and roll out", card: true,
    narration: "Before you rely on it, label fifty to a hundred of your own fields and run the evaluate command, to see how well it matches on your data, with and without your documents. Then run it for your team with Docker or as a Databricks App, where people sign in and get viewer, reviewer or owner access.",
    async run(s) {
      await s.html(card(`<h1>Make it yours</h1>
        <div class="term">python -m schema_compass.cli evaluate --gold your_labels.csv<br><span class="muted"># top-1 accuracy, recall@3, and no-source fields left unmatched</span></div>
        <div class="grid">
          <div class="tile"><b>1 · Measure on your fields</b><span>Label 50 to 100 target fields, including look-alikes and fields with no source.</span></div>
          <div class="tile"><b>2 · Write a glossary</b><span>Only the words that differ between the two systems: person ↔ patient, visit ↔ encounter.</span></div>
          <div class="tile"><b>3 · Feed it what you know</b><span>Earlier S2T sheets, Slack exports, notes, data dictionaries and profiles.</span></div>
          <div class="tile"><b>4 · Roll it out</b><span>Docker or a Databricks App, with viewer, reviewer and owner roles.</span></div>
        </div>`));
      await s.shot("");
    },
  },
  {
    id: "end", title: "Learn more", card: true, pause: 1.6,
    narration: "Everything in this walkthrough is in the repository, along with guides for adapting it to your domain and deploying it. Thanks for watching.",
    async run(s) {
      await s.html(card(`<h1>Try it on your own migration</h1>
        <p>Source, samples and guides:</p>
        <div class="term">github.com/sidbhaumik/schema-compass-ai</div>
        <ul style="margin-top:22px"><li><code>docs/adapt-to-your-domain.md</code>: measure, glossary, documents</li><li><code>docs/deploy.md</code>: Docker and Databricks Apps</li><li><code>samples/</code>: four ready-to-run scenarios</li></ul>`));
      await s.shot("");
    },
  },
];
