# Changelog

## 1.15.0 (2026-12-29)

### Backup and restore
- **Download backup** in **Project setup** saves everything in a project as one file: metadata, documents, column profiles, decisions, comments, assignments, rules, value mappings, sign-offs, data check results and activity.
- **New → Restore a backup** turns that file into a new project, on the same server or another one. That's also how to move a project from your own machine to a team server.
- **Deleted projects** in **Project setup** lists the projects you own that were deleted, with a button to bring each one back. It no longer takes an administrator editing files on the server.
- A backup leaves out who the project was shared with and its Slack or Teams webhook. Its contents are checked before anything is saved.

## 1.14.1 (2026-12-23)

### Fixed
- Data types that differ only in upper or lower case or spaces, such as `DECIMAL(12, 2)` and `decimal(12,2)`, no longer count as changed. Importing from Unity Catalog, which writes types in lower case, over an uploaded file flagged decisions to recheck and showed signed-off tables as changed when nothing had.

## 1.14.0 (2026-12-23)

### Unity Catalog import
- **Import from Unity Catalog** on the source and target cards of **Project setup** reads table and column names, types and comments straight from Databricks, so there's no CSV to export. Pick a catalog and its schemas, then replace the project's metadata or add to it.
- **Refresh** reads the same schemas again, says what changed, and lists decisions to recheck.
- Business names, and descriptions Unity Catalog doesn't have, are kept from the metadata already in the project. If tables would disappear from the project, the app lists them and asks first.
- It uses the warehouse and permissions of data checks (`SCHEMA_COMPASS_CHECK_WAREHOUSE`), so servers with data checks on have it already. On Databricks Apps people see only what their own access allows. Owners only; each import is recorded in the project's activity.

## 1.13.0 (2026-12-22)

### Data checks
- **Run checks** in a table's new **Data checks** box runs its data quality rules and key against the loaded table in Databricks, and shows how many rows the table has and how many break each rule. Each field's row in the table view shows its last result, and the box lists the last ten runs and says when the rules changed since.
- The app writes the one query a check runs from the saved rules; nothing typed by a reviewer runs as SQL. Only counts come back, never data rows, and **The query it runs** shows the SQL.
- On Databricks Apps with the `sql` user authorization scope, checks run with the signed-in person's own access (`SCHEMA_COMPASS_CHECK_AUTH=user`, the default). Set it to `app` to use the app's own credentials instead.
- Off until an admin names a SQL warehouse in `SCHEMA_COMPASS_CHECK_WAREHOUSE`. Runs need the reviewer role, are rate limited, time out after `SCHEMA_COMPASS_CHECK_TIMEOUT` seconds (120 by default), and are recorded in the project's activity.
- A new notification event tells the team channel when a run finds broken rules.

## 1.12.0 (2026-12-11)

### Notifications
- **Team channel:** project owners can connect a Slack or Microsoft Teams webhook under **Project setup → Notifications**. The channel hears when a field is assigned, someone comments, a table is signed off, or a metadata upload leaves decisions to recheck, with a link that opens the field. Owners choose which events to send and can send a test message.
- **Email:** with SMTP set up on the server (`SCHEMA_COMPASS_SMTP_HOST`, `SCHEMA_COMPASS_SMTP_FROM` and friends), people get an email when a field is assigned to them, or when someone comments on a field they're assigned to or have commented on. Owners can turn it off per project.
- Messages go out in the background and never slow down or break the app. Every delivery and failure is recorded in the project's activity, and the settings show the last five.
- The webhook URL is shown only to owners, and only as its host and last four characters. Webhooks must use `https` to Slack or Teams hosts unless an admin allows more with `SCHEMA_COMPASS_WEBHOOK_HOSTS`.
- Links like `#find?project=…&table=…&column=…` open that project and field directly.

## 1.11.0 (2026-12-11)

### dbt export
- **dbt project** (next to the S2T sheet downloads) and **dbt model** (in a table's **Table rules** box) download a dbt project built from the approved mappings: one model per target table, a `sources.yml` for the source tables it reads, and a `schema.yml` with descriptions from the target metadata and tests from the data quality rules.
- The model is the Draft SQL load query with `source()` references: approved columns, load rules, value mappings as `CASE` expressions, joins, filters and dedupe. Lines still to finish are marked `TODO`.
- Required becomes `not_null` (plus a blank-text check), unique becomes `unique`, allowed values become `accepted_values`, and pattern, range, maximum length and the table's key columns use generic tests shipped in the project, written for Snowflake and Databricks. It needs dbt 1.10 or later.
- Tables with nothing approved yet are left out and listed in the project's README.

### Fixed
- Draft SQL, value mappings, quality checks and profile queries for Databricks now escape quotes and backslashes in text with a backslash (`'O\'K'`). Databricks read the doubled quote (`'O''K'`) as two joined strings, so values with an apostrophe lost it, and regular expressions lost their backslashes (`\d+` became `d+`). Snowflake SQL is unchanged.

## 1.10.0 (2026-12-10)

### Data quality rules
- Set the acceptance criteria for each target field: required, unique, allowed values, a pattern (regular expression), a minimum and maximum, and a maximum length, with an optional note. Open them from **Rules** in a table's progress view or **Add rules** on a decision in **Find a source**. Every save is kept.
- Suggestions come from the mapped source column's profile (no nulls, all-distinct values, minimum and maximum) and from the field's value mapping (its target values as the allowed values).
- **Draft SQL** adds one check query over the load's output that counts the rows breaking each rule, written for Snowflake (`REGEXP_LIKE`) or Databricks (`RLIKE`). It warns when a required field has nothing filling it yet.
- The S2T Excel sheet has a **Data quality rules** tab. Sign-offs freeze the rules, so a changed rule marks the table as changed since its last sign-off.

## 1.9.0 (2026-12-10)

### Value mappings
- Record how a field's source codes become target values (`A` to `ACTIVE`, `Y` to `true`), and what happens to any other value: empty, kept, or a fixed value. Open it from a decision on **Find a source** or from **Values** in a table's progress view. Paste two columns from a spreadsheet, upload a CSV or Excel file, or start from the example values in a source column profile. Every save is kept.
- **Draft SQL** writes each value mapping as a `CASE` expression, with numbers and booleans written as such, and adds a check that lists source values the mapping doesn't cover.
- The S2T Excel sheet has a **Value mappings** tab. Sign-offs freeze value mappings, so a changed mapping marks the table as changed since its last sign-off.

## 1.8.0 (2026-12-10)

### Sign-off and frozen versions
- Project owners can sign off a target table once every field is mapped or confirmed as having no source and nothing needs rechecking. A sign-off freezes a numbered version of every field's decision and the table rules, with who signed it, when and a note. Versions are never changed.
- After a sign-off, any change to a decision, the table rules or the target metadata marks the table **Changed since v*N*** in the progress list. The table lists each change in plain words, and **Review changed fields one by one** opens them in the review queue. Sign off again to record the next version.
- Download any version as Excel, compare it with the current mapping or another version, and see each table's signed-off version in the S2T Excel summary.

### Fixed
- After an upgrade, browsers load the new script and stylesheet instead of reusing cached ones from the previous version, which could break pages until a hard reload. The page now links each file with a hash of its contents and asks browsers to check for a new page every time.

## 1.7.0 (2026-12-10)

### Table rules and draft SQL
- A table's progress view has a **Table rules** box: the driving table, joins with their type and condition, filters, the key columns that identify one row, which row to keep when a key repeats, and what one row means. It suggests a start from the approved mappings, warns when a mapped field reads from a table nothing joins or a condition names an unknown alias, and keeps every saved version. The S2T Excel sheet has a new **Table rules** tab.
- **Draft SQL** writes a load query for the table in Snowflake or Databricks SQL from the approved mappings and the table rules, with casts where types change and `TODO` marks for open fields, rules written as sentences and missing joins. Checks follow for row counts at each step, repeated keys and the target's row count. Schema Compass never runs it.

### Fixed
- An S2T Excel sheet uploaded as a reference document is read in full. Before, only the first tab (the progress summary) was read, so the upload found nothing.

## 1.6.0 (2026-12-05)

### Source browser
- A new **Sources** page lists every source table with how many of its columns feed a target field. Browse a table to see each column and every target field it feeds, as the main source or one of several, with links to open them. **Only columns nothing uses** finds data no one has mapped yet, and **Download column usage (CSV)** exports the whole picture for impact checks.

### Comments and assignment
- Each field on **Find a source** has a **Discussion**: comments everyone on the project can read, and an assignee. Behind sign-in, comments are recorded under the signed-in user and fields are assigned to email addresses. Nothing is edited or deleted; reassigning keeps the history.
- **Decisions → Assigned fields** lists open assigned fields with their latest comment, filtered to **Mine** or **Everyone**, and **Review these one by one** opens them in the review queue. A table's progress view shows each field's assignee and comment count. Press `c` on **Find a source** to write a comment.

### Column profiles
- Owners can upload column profiles (row count, share empty, distinct values, range and a few examples) for the source and target. They show next to each candidate, on the target field and in the source browser. Schema Compass still never reads data: **Profile query** on a source table gives a ready-made Snowflake or Databricks query to run, check and upload. Example values are optional, trimmed to five short values, and left out of the generated query.

## 1.5.0 (2026-12-05)

### Review faster
- **Review queue.** **Review open fields one by one** (on a table's progress view and in the bulk mapping table) opens each to-do field, then each needs-research field, on **Find a source**. After a decision the next field opens; a rejection shows the next-best source instead. **Skip**, **Previous** and a progress bar move through the queue.
- **Keyboard shortcuts** on **Find a source**: `a` approve, `r` reject, `e` needs research, `n` no source, `o` other source, `s`/`→` skip, `←` previous, `?` help. `Ctrl`/`⌘`+`Enter` saves a decision.

### Excel
- Mapping sheets, bulk results and the S2T sheet download as Excel as well as CSV: one sheet per table, coloured status, frozen headers, filters, and dropdowns for `reviewer_status` and `mapping_type`. Text that starts with `=` stays text. The S2T workbook starts with a progress summary.
- Importing a reviewed workbook reads the mapping sheet even if another tab was active when it was saved.

### Change warnings
- Decisions now record the target and source data types. When new metadata is uploaded, decisions whose columns were dropped or renamed, or whose types changed, are listed under **Decisions to recheck**, flagged on the field's card and the table's progress view, and counted in the upload message. A new decision clears the warning. Existing decision logs are upgraded automatically; their older decisions are checked for missing columns only.

## 1.4.0 (2026-12-03)

### Review workflow
Analysts can now finish a mapping inside the app, not just shortlist it.
- **Choose any source.** **Use a different source…** searches every source column by name, business name, description or table, for fields the tool didn't suggest. Candidates can be approved even when the verdict is "No reliable source".
- **Confirm "no source".** A new decision records that a target field has no source, and how it's filled: left empty, a constant or default, a generated key, or derived in the target.
- **Load rules.** Decisions record how the target is filled (direct, transformed, lookup or combined), other source columns used, and a load rule. AI review's suggested rule is filled in for you.
- **Review in bulk.** The bulk mapping table shows each field's status, with **Approve**, **Other…** and **No source** on every row, and **Approve all "Use this source"**.
- **Progress per table.** **Decisions** shows mapped, no source, needs research and to-do counts for every target table, with a column-by-column view.
- **Spreadsheet round trip.** Mapping sheets now include each field's recorded status, source, mapping type, load rule, reviewer and notes. A reviewed sheet can be uploaded back as decisions; unchanged rows aren't repeated.
- **S2T export.** `approved.csv` now holds one row per decided field (the current decision), with status, mapping type, load rule and other sources. Table names no longer carry the platform prefix, so the sheet is read correctly when uploaded into the next project.
- Decisions are checked against the project's metadata, so a typo can't record a mapping to a column that doesn't exist. Existing decision logs are upgraded automatically.

## 1.3.0 (2026-12-01)

### Confidence
- **Calibrated confidence.** Column scores now pass through a curve that maps the raw score to how often a top answer with that score was actually right, so the decision labels mean what they say. There's one curve each for keyword-only and embeddings, with and without a glossary, fitted by `python -m benchmarks.calibrate` on the benchmark's development tables and the bundled samples, and shipped in `schema_compass/calibration.json`. The ranking doesn't change, reviewer approvals and rejections still pin scores, and each candidate keeps its `raw_score`. Table matches and AI review blends aren't calibrated yet.
- On held-out benchmark tables with a glossary: calibration error 11 → 8 points, "Use this source" right 11 times in 14, right answers confident enough to recommend 33% → 56%, and correct decisions overall 54% → 60%. The cost: fewer no-source fields are left unmatched (80% → 66%); most land in "Possible source, needs research", and 3 of 44 score 60+ (up from 1). Without a glossary, held-out calibration error rises from 6 to 10 points, because raw scores were already close on this benchmark.
- The benchmark's calibration error now counts every field, including those with no source, and the runner has `--raw` to report uncalibrated scores. CI fails if held-out calibration error goes above 12 points (10 with the glossary).

### Documentation
- The README is now a shorter, task-focused guide. New sections cover whether it fits your project and what accuracy to expect, writing a glossary is its own step, and there's a getting-good-results checklist. Deployment, configuration, matching internals, the API and adapting it to a new domain moved to guides in `docs/`, and detailed sample results moved to `benchmarks/README.md`.

### Benchmark
- New independent benchmark: Synthea → OMOP CDM v5.4, built from the OHDSI community's published field-level ETL mappings (227 target fields, pinned Apache-2.0 sources, two documented corrections). `python -m benchmarks.runner synthea_omop` compares Schema Compass with a name-similarity baseline. It reports accuracy by mapping type, top-3/top-5 recall, mean reciprocal rank, abstention on fields with no source, calibration and speed.
- Results: the top suggestion is right for 20% of fields (right column in the top 5 for 34%, or 40% with embeddings), 86% of no-source fields are correctly left unmatched, and 3% of no-source fields get a confident wrong answer. A failure analysis shows domain vocabulary and weak table context cause most misses.
- CI now fails if a change drops these results.

### Matching
- **The matched table counts.** Columns from source tables that score well below the best-matched table are scaled down, so look-alike names elsewhere in the source no longer outrank the matched table's own columns.
- **Generic column names** such as `ID` or `CODE`, when shared by several tables, are compared together with their table name.
- **Project glossaries.** Upload a CSV with `term,equivalent` columns to teach the matcher your own vocabulary (e.g. `person,patient`). It applies to that project only. Up to 2,000 equivalences, looked up by first word so matching stays fast.
- Benchmark: split into development and held-out tables. On held-out tables the right column is ranked first for 31% of fields with metadata alone (up from 12%), 60% with a 10-line glossary, and 73% with glossary and embeddings. With the glossary, raw confidence was too cautious and fewer no-source fields were left unmatched (80%); see Confidence above. A first version reported 83%, but two glossary entries had leaked held-out answers and were removed.
- Turning on embeddings no longer lowers accuracy on the bundled samples. The dense signal now embeds only business names and descriptions, gets a 20% share instead of 45%, and ignores cosines at or below 0.30 (`Weights.dense_floor` / `dense_ceiling`). Embeddings-on is now at least as accurate as keyword-only on all four samples and fixes the clinic `SCHEDULED_AT` false abstention. A new test checks this when `sentence-transformers` is installed.

### Build
- Pull requests now build the Docker image for amd64 and arm64 and smoke-test the container (health, sample project, security headers, CSRF), without publishing anything. Tests, the dependency scan, CodeQL and the image check are required to pass before merging to `main`.
- GitHub Actions updated: `actions/checkout` v7, `docker/setup-buildx-action` v4, `docker/login-action` v4, `docker/metadata-action` v6, `docker/setup-qemu-action` v4.

## 1.2.0 (2026-11-28)

### Security
- **Fixed identity spoofing.** Earlier versions trusted `X-Forwarded-Email` on every request, so anyone who could reach a directly exposed server could record decisions under someone else's name. Identity headers are now trusted only in `proxy` mode (`SCHEMA_COMPASS_AUTH=proxy`, automatic on Databricks Apps). Requests without identity are rejected.
- **Project roles** (viewer, reviewer, owner), workspace admins (`SCHEMA_COMPASS_ADMINS`), private-by-default projects, an optional "everyone can view" setting, and a per-project activity log.
- **Request protections:** a CSRF header on state-changing requests, a strict Content-Security-Policy (the UI's script and styles moved to `/static`), frame and sniffing protection, and rate limits on uploads, bulk mapping, AI review and writes.
- **Upload hardening:** Excel zip-bomb and fake-file checks, row and column limits, and spreadsheet formula-injection protection in CSV exports.
- **Supply chain:** pinned `requirements.lock` used by Docker and CI, `pip-audit` and CodeQL in CI, and weekly Dependabot updates. Added `SECURITY.md` and `CONTRIBUTING.md`.
- The Docker quick start now publishes the port on `127.0.0.1` only.
- Member email validation uses a linear check instead of a backtracking regular expression (CodeQL `py/polynomial-redos`).


## 1.1.0 (2026-11-24)

### Sample datasets
- Three new fictional scenarios alongside the retail one:
  - **SaaS product analytics**: camelCase tracker tables, Snowflake → Databricks.
  - **Clinic network EHR**: clinical abbreviations and an Excel S2T sheet, Databricks → Snowflake.
  - **People analytics**: an HRIS export in Excel with its own headers → Databricks.
- Every sample has reference documents, an answer key, a bulk-mapping list and a README. The demo folder moved to `samples/retail-acquisition`.
- **New → Create** turns any sample into a ready project with suggested searches. **Download files** gets the raw files to practice uploading. Suggested searches now show what each one demonstrates.

### Matching
- Evidence is read sentence by sentence. "Use X" or "not X" counts only when the same sentence names the target, so a note about one field no longer sways a look-alike field.
- "No source" notes that name specific columns apply only to those columns.
- Cautions such as "heads up", time zones or unit conversions appear as checks before use, rather than raising or lowering the score.
- Added clinical, HR and product-analytics abbreviations, and synonyms such as employee/worker and leave/absence.

## 1.0.0 (2026-11-22)

First public release.

### Matching
- Hybrid matching of target tables and columns against source metadata. It combines abbreviation-aware name similarity, description similarity and optional sentence-transformer embeddings.
- Each match is scored on the parent table's fit, data type compatibility, field role (identifier vs name vs amount) and text width.
- Evidence from team knowledge: S2T sheets (`.csv`, `.xlsx`), Slack channel exports (`.json`) and notes (`.md`, `.txt`), including warnings and "no source exists" statements.
- Reviewer decisions feed back into ranking: approvals are pinned, rejections suppressed.
- Optional AI review with Claude adds a verdict, rationale and suggested load rule for each candidate.

### Self-service web app
- Projects created in the browser, with source and target metadata uploaded as CSV or Excel. Headers are detected flexibly, and each upload gets a data-quality report.
- A decision card for each lookup: verdict, 0–100 confidence, plain-language reasons, checks before use, and a "How we found this" trace.
- Bulk mapping for a whole table or an uploaded list of fields, with a spreadsheet export.
- A decisions log, with export of approved mappings as an S2T sheet.
- The reviewer is filled in automatically from SSO or Databricks Apps identity headers.

### Deployment
- Docker image with a health check and a persistent `/data` volume, published to `ghcr.io/sidbhaumik/schema-compass-ai`.
- Databricks Apps support, with projects persisted on a Unity Catalog volume.
- CLI for matching, S2T drafts, evaluation against gold labels and Unity Catalog metadata harvesting.

### Known limitations
- No built-in login. Run locally or behind an identity-aware proxy or Databricks Apps.
- Scoring weights were tuned on the bundled synthetic demo. Validate on labeled pairs from your own migration before relying on the confidence bands.
- Volume-backed storage assumes a single app instance.
