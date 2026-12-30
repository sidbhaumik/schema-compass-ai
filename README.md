<h1>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/banner-dark.svg">
    <img src="docs/banner-light.svg" width="100%" alt="Schema Compass: a compass needle swings to the source column for each target field and draws a line between them">
  </picture>
</h1>

**Find the right source table and column for every field of a target data product, with a confidence score, a plain-language recommendation, and the evidence behind it.**

When teams migrate or consolidate data in Snowflake or Databricks, analysts spend days searching the source system for the column that feeds each target field. Names rarely line up (`CRT_DT` vs `signup_date`), and the real answer often sits in an old mapping spreadsheet or a Slack thread. You give Schema Compass a target table and column. It reads the target's definition, searches the source metadata by meaning and keywords, checks your team's documents, and ranks the likely sources: how sure it is, why, and what to verify before using one.

![Schema Compass recommending a source column with confidence, reasons and checks](docs/find-a-source.jpg)

- **Self-service web app.** Upload metadata in the browser; no code or config files.
- **Explainable.** Every answer shows a confidence score, the reasons, checks to make before use, and how it was found.
- **Uses team knowledge.** Earlier source-to-target (S2T) sheets, Slack exports, notes and a project glossary confirm or warn against candidates.
- **Learns from reviewers.** Approved mappings rank first in later searches; rejected ones are suppressed.
- **Hands over a finished spec.** Exports an S2T workbook, draft load SQL or a dbt project with tests, and keeps the team posted in Slack or Teams as fields are assigned, discussed and signed off.
- **Metadata only.** It never reads your actual data rows. Optional data checks run your quality rules in Databricks and bring back counts only.

### Watch the walkthrough

[![Schema Compass walkthrough video: 6 minutes 10 seconds, narrated](docs/walkthrough-video.jpg)](https://github.com/sidbhaumik/schema-compass-ai/releases/download/v1.15.0/schema-compass-demo.mp4)

A narrated tour for data and business analysts (6:10). It covers finding a source and its evidence, recording decisions, bulk mapping, value mappings, data quality rules, draft load SQL and sign-off, the dbt project for engineers, data checks on the loaded table, importing metadata from Unity Catalog, notifications, how to adapt the app to your own migration, and backing up and restoring a project. The link downloads the [MP4](https://github.com/sidbhaumik/schema-compass-ai/releases/download/v1.15.0/schema-compass-demo.mp4) (17 MB). [Subtitles](https://github.com/sidbhaumik/schema-compass-ai/releases/download/v1.15.0/schema-compass-demo.srt) and [chapter times](https://github.com/sidbhaumik/schema-compass-ai/releases/download/v1.15.0/schema-compass-demo-chapters.txt) are also available. To record it again after changing the app, see [`scripts/demo`](scripts/demo/README.md).

## Contents

- [Is it a fit?](#is-it-a-fit)
- [What accuracy to expect](#what-accuracy-to-expect)
- [Get started in five minutes](#get-started-in-five-minutes)
- [Try the samples](#try-the-samples)
- [Use it on your own migration](#use-it-on-your-own-migration)
- [Getting good results](#getting-good-results)
- [Where your data goes](#where-your-data-goes)
- [Deploy for a team](#deploy-for-a-team)
- [Learn more](#learn-more)
- [Troubleshooting](#troubleshooting)

## Is it a fit?

**Good fit:** any project where people map fields from one data model to another and the names don't line up.
- Migrating or consolidating warehouses, for example after an acquisition.
- Building target data products in Snowflake or Databricks from legacy sources.
- Mapping onto a standard model such as OMOP, or a canonical enterprise model.
- Drafting the S2T sheet for a whole table before reviewing it.

**What it doesn't do:**
- It never reads data rows, so it can't confirm two columns hold the same values. You can upload a few statistics per column (optional [column profiles](#column-profiles-optional)) to make that check quicker, but still check samples before loading.
- It suggests **one source column per target field**. Derived fields (calculated from several columns), joins and code translations show up as "no reliable source", or as a note, rather than a full transformation rule.
- It doesn't run ETL. The output is a reviewed mapping, an S2T spreadsheet and a draft load query per table for your engineers to finish and run.

## What accuracy to expect

Schema Compass is a **shortlisting assistant, not autopilot**. On an [independent benchmark](benchmarks/README.md), a real migration mapped by outside experts (Synthea patient data onto 16 tables of the OMOP model), scored on tables that weren't used for tuning:

| Setup | Right column ranked first | Right column in the top 5 |
| --- | ---: | ---: |
| Names and types only, no documents | 31% | 62% |
| + a 10-line project glossary | 60% | 65% |
| + glossary and embeddings | 73% | 85% |
| *Searching by name alone, for comparison* | *2%* | *2%* |

Confidence is calibrated, so the labels mean what they say: with a glossary, held-out answers labeled "Use this source" were right 11 times in 14, and fields with no real source rarely scored 60 or more (7%). Results improve a lot with source descriptions, a glossary and earlier mapping documents ([see below](#getting-good-results)). The bundled samples score near 100%, but they were written for this project, so the benchmark is the number to trust. To measure it on your own fields, see [adapting it to your domain](docs/adapt-to-your-domain.md).

## Get started in five minutes

### Option A: Python

You need Python 3.11 or later and Git. Check with `python3 --version` (on Windows, `py --version`). On macOS, Apple's built-in Python is 3.9, so run `brew install python@3.12` or use the installer from [python.org](https://www.python.org/downloads/), then open a new terminal.

macOS and Linux:

```bash
git clone https://github.com/sidbhaumik/schema-compass-ai.git
cd schema-compass-ai
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m schema_compass.cli serve
```

Windows (PowerShell):

```powershell
git clone https://github.com/sidbhaumik/schema-compass-ai.git
cd schema-compass-ai
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m schema_compass.cli serve
```

Open **http://127.0.0.1:8000** and stop the server with `Ctrl+C`. Next time, `cd schema-compass-ai`, activate the environment again, and run the last command.

### Option B: Docker

No clone needed. The image runs on Intel/AMD and Apple Silicon.

```bash
docker run -d --name schema-compass -p 127.0.0.1:8000:8000 -v compass-data:/data ghcr.io/sidbhaumik/schema-compass-ai:1.15.0
```

Open **http://localhost:8000**.
- **Stay local:** `127.0.0.1:` keeps the app reachable only from your machine, which matters because single-user mode has no sign-in.
- **Storage:** projects live in the `compass-data` volume and survive restarts and upgrades. Stop with `docker stop schema-compass`.
- **AI review:** add `-e ANTHROPIC_API_KEY=sk-ant-...` to the command.

## Try the samples

On first start the app creates the **Retail acquisition** sample project. Click the suggested searches under the search box; each one explains what it demonstrates. For example, `product_catalog` / `product_name` picks `ITEM_DESC`, not `SKU_ID` (an identifier) and not `ITEM_LONG_DESC` (which a Slack thread says holds marketing copy).

Four fictional scenarios ship with the app. Select **New**, then **Create** next to one, or **Download files** to practice the upload flow.

| Sample | Source → target | Shows |
| --- | --- | --- |
| [Retail acquisition](samples/retail-acquisition/) | Snowflake (abbreviated names) → Databricks + Snowflake | A deprecated look-alike table, S2T and Slack evidence, Y/N to boolean, a table with no source |
| [SaaS product analytics](samples/saas-product-analytics/) | Snowflake (camelCase) → Databricks | camelCase names, VARIANT to JSON, timestamp to date, time zones |
| [Clinic network EHR](samples/clinic-network/) | Databricks (clinical codes) → Snowflake | Clinical abbreviations, an Excel S2T sheet, text-to-number cautions, a calculated field |
| [People analytics (HR)](samples/people-analytics/) | Excel HRIS export → Databricks | Non-standard Excel headers, close look-alikes, percent to fraction |

Each sample folder has a README, an answer key and a ready-made bulk-mapping list. All sample data is fictional metadata.

## Use it on your own migration

### 1. Create a project

Select **New** and name it, for example "Warehouse consolidation wave 2". A project holds one source metadata set, one target metadata set, your documents and reviewers' decisions. Use one project per migration or wave.

### 2. Export metadata from each platform

**On Databricks?** If an administrator has [turned it on](docs/configuration.md#unity-catalog-import), skip the export for tables in Unity Catalog: in **Project setup**, select **Import from Unity Catalog…**, pick a catalog and its schemas, and later select **Refresh** to pick up changes.

Otherwise you need two files with one row per column: the **source** (where data comes from) and the **target** (what you're building). Export them from the information schema and download the results as CSV:

<details>
<summary><b>Snowflake</b>: replace <code>MY_DB</code></summary>

```sql
SELECT 'SNOWFLAKE'                                                   AS PLATFORM,
       c.TABLE_CATALOG || '.' || c.TABLE_SCHEMA || '.' || c.TABLE_NAME AS TABLE_PHYSICAL_NAME,
       NULL                                                          AS TABLE_LOGICAL_NAME,
       t.COMMENT                                                     AS TABLE_DESCRIPTION,
       c.COLUMN_NAME                                                 AS COLUMN_PHYSICAL_NAME,
       NULL                                                          AS COLUMN_LOGICAL_NAME,
       c.COMMENT                                                     AS COLUMN_DESCRIPTION,
       c.DATA_TYPE                                                   AS COLUMN_DATATYPE,
       c.CHARACTER_MAXIMUM_LENGTH                                    AS COLUMN_LENGTH
FROM MY_DB.INFORMATION_SCHEMA.COLUMNS c
JOIN MY_DB.INFORMATION_SCHEMA.TABLES t
  ON t.TABLE_SCHEMA = c.TABLE_SCHEMA AND t.TABLE_NAME = c.TABLE_NAME
WHERE c.TABLE_SCHEMA <> 'INFORMATION_SCHEMA'
ORDER BY 2, c.ORDINAL_POSITION;
```
</details>

<details>
<summary><b>Databricks (Unity Catalog)</b>: replace <code>my_catalog</code></summary>

```sql
SELECT 'DATABRICKS'                                                    AS PLATFORM,
       concat_ws('.', c.table_catalog, c.table_schema, c.table_name)   AS TABLE_PHYSICAL_NAME,
       NULL                                                            AS TABLE_LOGICAL_NAME,
       t.comment                                                       AS TABLE_DESCRIPTION,
       c.column_name                                                   AS COLUMN_PHYSICAL_NAME,
       NULL                                                            AS COLUMN_LOGICAL_NAME,
       c.comment                                                       AS COLUMN_DESCRIPTION,
       c.full_data_type                                                AS COLUMN_DATATYPE,
       c.character_maximum_length                                      AS COLUMN_LENGTH
FROM my_catalog.information_schema.columns c
JOIN my_catalog.information_schema.tables t
  ON t.table_schema = c.table_schema AND t.table_name = c.table_name
WHERE c.table_schema <> 'information_schema'
ORDER BY 2, c.ordinal_position;
```
</details>

- **Headers are flexible.** `table_name`, `column_name`, `description`, `data_type`, and separate catalog and schema columns are all recognized. Only a table name and a column name are required.
- **Two platforms in one target?** If your target spans both, combine the rows into one file; the `PLATFORM` column keeps them apart.
- **Add business names and descriptions from your data dictionary.** They're the strongest matching signals.

Examples: [`samples/retail-acquisition/source_metadata.csv`](samples/retail-acquisition/source_metadata.csv), or an [Excel export with HRIS-style headers](samples/people-analytics/source_metadata.xlsx).

### 3. Upload the metadata

In **Project setup**, drop the source file on card 1 and the target file on card 2 (CSV or Excel, up to 25 MB). Each upload shows a quality report: how many tables and columns, what share have descriptions, business names and data types, plus tips. Upload again any time to replace a file.

#### Column profiles (optional)

A profile is a few statistics per column: row count, share empty, distinct values, minimum, maximum and a few examples. They appear next to each candidate and in the source browser, so you can confirm a mapping at a glance ("is this really the refund amount?"). Schema Compass never connects to your data. Instead, an owner:

1. Opens **Sources**, browses a table and selects **Profile query**. This gives a ready-made Snowflake or Databricks query that profiles every column of that table.
2. Runs it, checks the result and saves it as CSV.
3. Drops it under **Project setup → Column profiles** (source or target).

Only `table_name` and `column_name` are required, plus any of `row_count`, `null_pct` (or `null_count`), `distinct_count`, `min_value`, `max_value` and `sample_values` (separated by `|`). The setup page has a template. The query deliberately leaves out example values; add them only for columns where that's appropriate, and remove min/max for sensitive columns.

### 4. Write a glossary (recommended)

List the words that differ between the two systems in a CSV with `term,equivalent` columns, and drop it on card 3:

```csv
term,equivalent
person,patient
visit,encounter
end,stop
```

On the benchmark, a 10-line glossary roughly doubled how often the right column came first. Only list words that genuinely differ; common abbreviations such as `CUST` or `AMT` are already expanded. A glossary can make look-alike fields with no source seem like matches, so check a few. More tips are in [writing a glossary](docs/adapt-to-your-domain.md#2-write-a-glossary).

### 5. Add reference documents

Also on card 3, add anything that records past mapping decisions:

| Document | Format | Contents |
| --- | --- | --- |
| Earlier S2T mapping sheets | `.csv`, `.xlsx` | `target_table, target_column, source_table, source_column`, plus optional `transformation` and `notes` |
| Slack conversations | `.json` | A channel export; replies are grouped by thread |
| Notes, data dictionaries, runbooks | `.md`, `.txt` | Any text, split by heading |

Explicit S2T rows count strongly. Sentences like "use X, not Y" or "X is deprecated" raise or lower candidates, and cautions like "heads up: values like '<5'" become checks before use. See [how documents become evidence](docs/how-it-works.md#how-documents-become-evidence).

### 6. Find a source

On **Find a source**, type a target table (physical or business name), optionally a column, and select **Find source**. Leave the column blank to find the best source *table*.

| Part of the card | Meaning |
| --- | --- |
| **Decision** | **Use this source** (80+, clear lead), **Likely source, confirm before using** (60–79), **Possible source, needs research** (40–59), or **No reliable source found** (under 40) |
| **Why** | Plain-language reasons, such as "An earlier source-to-target sheet maps it this way" |
| **Check before using** | Width, type conversions, time zones, close runner-ups and warnings from documents |
| **How we found this** | Each step the engine took |
| **All candidates** | The other options, ranked. You can approve one of these instead. |
| **Decision on record** | What a reviewer already decided for this field, with the load rule, shown above the card. If the metadata changed since then, it says what changed. |

### 7. Record decisions

On the card, choose **Approve this mapping**, **Reject** or **Needs research**. If the suggestions are wrong, there are two more options:
- **Use a different source…** searches every source column by name, business name, description or table, so you can map a field the tool didn't suggest.
- **No source needed** records that the target has no source. Say how it's filled: left empty, a constant or default, a generated key, or derived from other target fields.

When you approve, you can also record:
- **How the target is filled:** direct, transformed, a code lookup, or combined from several columns.
- **Other source columns used,** for fields built from more than one column.
- **A load rule,** such as `TRIM(FIRST_NM) || ' ' || TRIM(LAST_NM)`. If AI review suggested a rule, it's filled in for you.

Approvals pin a mapping near the top of later searches; rejections push it down.

**Discussion.** Below the card, each field has a discussion: comments anyone on the project can read, and an assignee. Use it to ask the person who knows the source system ("is this the free-text reason or the code?") and assign the field to them. Their open fields appear under **Decisions → Assigned fields**, where **Mine** shows what's waiting for you and **Review these one by one** opens them in the review queue. With [notifications](docs/configuration.md#notifications) on, the assignee gets an email, and the team's Slack or Teams channel hears about assignments, comments and sign-offs, with a link straight to the field. Comments are kept with the field, not with a decision, so they survive decisions changing.

**Review queue.** To work through a table's open fields one after another, select **Review open fields one by one** on the table's progress view (or in the bulk mapping table). Each field opens on **Find a source**; after you approve, mark no source or needs research, the next field opens. A rejection shows the next-best source for the same field. **Skip** and **Previous** move through the queue.

**Keyboard shortcuts** work on **Find a source** when the cursor isn't in a text box: <kbd>a</kbd> approve, <kbd>r</kbd> reject, <kbd>e</kbd> needs research, <kbd>n</kbd> no source, <kbd>o</kbd> choose a different source, <kbd>s</kbd> or <kbd>→</kbd> skip, <kbd>←</kbd> previous, <kbd>?</kbd> the full list. In the decision window, <kbd>Ctrl</kbd>/<kbd>⌘</kbd>+<kbd>Enter</kbd> saves.

### 8. Map many fields at once

On **Bulk mapping**, pick a target table to map every column, or upload a CSV/Excel list with `target_table` and optional `target_column` (a template link is on the page; up to 5,000 columns). The table shows each field's recommendation and its current status, and you can decide right there:
- **Approve** the suggestion, choose **Other…** source, or mark **No source**, row by row.
- **Approve all "Use this source"** accepts every high-confidence suggestion still to do, after a confirmation. Each is recorded under your name and can be changed later.

Download the results as **Excel** or **CSV**. The download has the recommendation, confidence, reasons, checks and two alternatives for each field, plus its recorded status, source and load rule.

### 9. Track progress and export the S2T sheet

**Decisions** shows, for every target table, how many fields are mapped, have no source, need research or are still to do. Select **Review** on a table to see each column's decision, source, load rule and reviewer, open any field, or download that table's mapping sheet.

- **Review offline:** fill in the downloaded mapping sheet's `reviewer_status` column (Mapped, No source, Needs research or Rejected), and optionally `mapped_source_table`, `mapped_source_column`, `mapping_type`, `transformation`, `additional_sources` and `notes`. Then upload it under **Import a reviewed spreadsheet**. A Mapped row with no mapped source accepts the suggested one. Blank statuses are skipped, and rows that match the recorded decision aren't repeated.
- **Excel:** mapping sheets download as Excel with frozen headers, filters, coloured status and dropdowns for `reviewer_status` and `mapping_type`, so the reviewed file imports back cleanly. A second tab explains how to fill it in.
- **Export:** the **S2T sheet** (Excel or CSV) gives every decided field with its source, mapping type, load rule, other sources, reviewer and notes. The Excel version starts with a progress summary and has one tab per target table. Upload it into the next wave's project as a reference document; every tab is read.
- **Table rules:** a table's progress view has a **Table rules** box for what applies to the whole table: the driving table, the joins (inner, left or full, with their conditions), filters, the key columns that identify one row, which row to keep when a key repeats, and what one row means. Until rules are saved, it suggests a start from the approved mappings, and it warns when a mapped field reads from a table nothing joins. Every save is kept as a new version, and the S2T Excel sheet gets a **Table rules** tab.
- **Draft SQL:** **Draft SQL** writes a load query for the table in the source platform's SQL from the approved mappings and the table rules. Direct mappings become column references, transformations written as SQL are used as written, and rules written as sentences, open fields and missing joins are marked `TODO`. Casts are added where the type changes. Checks follow: rows in the driving table, rows after joins and filters, rows the load produces, repeated keys and the target's row count. Schema Compass never runs it; copy or download it and run it where you have access.
- **dbt export:** **dbt project** (next to the S2T sheet downloads) or **dbt model** (in a table's **Table rules** box) downloads a dbt project for engineers: a model per target table built like Draft SQL but reading through `source()`, a `sources.yml`, and a `schema.yml` with descriptions and tests from the data quality rules (`not_null`, `unique`, `accepted_values`, and generic tests for patterns, ranges, lengths and the table's key). It needs dbt 1.10 or later; search the models for `TODO` before running `dbt build`.
- **Value mappings:** for a field whose codes need translating (`A` to `ACTIVE`, `Y` to `true`), select **Add codes to translate** on its decision in **Find a source**, or **Values** on its row in a table's progress view. List each source value and the target value it becomes, and say what happens to any other value: empty, kept as it is, or a fixed value. Paste two columns from a spreadsheet, upload a CSV or Excel file with `source_value` and `target_value` columns, or start from the example values in an uploaded column profile. Draft SQL writes the mapping as a `CASE` expression and adds a check for source values it doesn't list. The S2T Excel sheet gets a **Value mappings** tab, and sign-offs freeze them.
- **Data quality rules:** the acceptance criteria for each target field. A field can be required, unique, limited to allowed values, made to match a pattern, kept within a minimum and maximum, or given a maximum length. Open **Rules** on a field's row in a table's progress view, or **Add rules** on its decision in **Find a source**. A source column profile suggests rules (no nulls suggests required, all-distinct values suggest unique), and a value mapping's target values can become the allowed values. Draft SQL adds one check query that counts the rows breaking each rule, so every count should be 0. The S2T Excel sheet gets a **Data quality rules** tab, and sign-offs freeze the rules.
- **Data checks:** once a table is loaded in Databricks, **Run checks** in its **Data checks** box runs its quality rules and key against the real table and shows how many rows break each rule, next to each field. Only counts come back, and on Databricks Apps each check runs with the person's own access. An admin turns it on by naming a SQL warehouse; see [Data checks](docs/configuration.md#data-checks).
- **Sign-off:** when every field of a table is settled (mapped or no source) and nothing needs rechecking, a project owner can **sign off** the table under **Sign-off** in its progress view. That freezes a numbered version of every field's decision and the table rules, with who signed it, when and an optional note. If a decision, the rules or the target metadata changes afterwards, the table shows **Changed since v1** in the progress list, with a plain list of what changed and **Review changed fields one by one**. Sign off again to record version 2. Every version stays available: download it as Excel, or compare it with the current mapping or another version. The S2T Excel summary shows each table's signed-off version and whether it changed since.
- **Decisions to recheck:** when you upload new metadata, Schema Compass checks every recorded decision against it. If a target or source column was dropped or renamed, or its data type changed, the decision is listed under **Decisions to recheck**, and the upload message says how many. Open each one, or select **Review these one by one**; a new decision clears the warning.

### 10. Browse the source system

**Sources** lists every source table with how many of its columns feed a target field. Browse a table to see each column, its profile, and every target field it feeds, whether as the main source or one of several. Use it to:
- **Check impact** before a source column is changed or dropped.
- **Find missed data:** tick **Only columns nothing uses** to see source columns no target field maps to yet.
- **Export** every column and what it feeds with **Download column usage (CSV)**.

## Getting good results

1. **Add descriptions and business names** to the metadata, especially the source's. They're the strongest signals, and the quality report shows what's missing.
2. **Write a glossary** of the words that differ between the two systems (step 4).
3. **Upload earlier S2T sheets** and relevant Slack threads or notes (step 5).
4. **Review the top 5, not just #1.** On unfamiliar data the right answer is often second or third. "Possible source, needs research" (40–59) means about even odds, so check those fields by hand.
5. **Decide as you go, including "no source".** Decisions improve later searches, show progress per table, and export as the finished S2T sheet.
6. **Optional:** turn on [embeddings](docs/configuration.md#embeddings), which helped most together with a glossary, and [AI review with Claude](docs/configuration.md#ai-review).
7. **Before relying on it for a program,** [measure it on 50–100 of your own fields](docs/adapt-to-your-domain.md#1-measure-it-on-your-own-fields-first).

## Where your data goes

- **Stays on your server:** uploaded metadata, documents, decisions and exports. They live in `./workspace` (`/data` in Docker), or wherever `SCHEMA_COMPASS_HOME` points. Back up that folder, or save one project at a time with **Project setup → Download backup**.
- **Moving a project:** download its backup, then select **New → Restore a backup** on the other server. The backup holds your team's decisions, comments and names, so store it carefully.
- **Never touched:** actual data rows. Column profiles are statistics an owner chose to upload; Schema Compass never connects to the data to compute them.
- **Sent to Anthropic only when AI review is ticked:** the target field's metadata, the top candidates' metadata and related document snippets.
- **Deleting a project** only hides it. Its files stay in place, and an owner can bring it back from **Project setup → Deleted projects**.

## Deploy for a team

Out of the box, Schema Compass is single-user and has no sign-in, so keep it on `127.0.0.1`. For a team, run it behind your organization's sign-in with `SCHEMA_COMPASS_AUTH=proxy`; Databricks Apps does this automatically. Each project then has **viewers, reviewers and owners**, new projects are private to their members, and every change is recorded in an activity log.

**[docs/deploy.md](docs/deploy.md)** has the step-by-step for Docker, a VM and Databricks Apps (with storage on a Unity Catalog volume). The security model is in [SECURITY.md](SECURITY.md).

## Learn more

| Guide | Covers |
| --- | --- |
| [Walkthrough video](https://github.com/sidbhaumik/schema-compass-ai/releases/download/v1.15.0/schema-compass-demo.mp4) | A narrated 6-minute tour of the whole workflow, from finding a source to sign-off, the dbt handover, data checks, the Unity Catalog import, and backup and restore |
| [Adapting it to your domain](docs/adapt-to-your-domain.md) | Measuring accuracy on your own fields, glossaries, documents, adding samples and benchmarks |
| [How matching works](docs/how-it-works.md) | Matching signals, how documents become evidence, confidence bands, scale |
| [Deploying for a team](docs/deploy.md) | Sign-in modes, roles, Docker, VM, Databricks Apps |
| [Configuration](docs/configuration.md) | Every setting, AI review, embeddings, limits |
| [Command line and API](docs/api.md) | CLI commands and the REST API |
| [Benchmarks](benchmarks/README.md) | The independent benchmark, full results and what still fails |
| [Security](SECURITY.md) · [Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md) | Reporting vulnerabilities, development setup, release history |

## Troubleshooting

| Problem | Fix |
| --- | --- |
| `zsh: command not found: python` | macOS and Linux ship `python3`. Create the environment with `python3 -m venv .venv`; after `source .venv/bin/activate`, `python` works. |
| `Schema Compass needs Python 3.11 or later`, or errors mentioning `tomllib` or `X \| None` | The environment was made with an older Python, such as Apple's 3.9. Install 3.11+, delete `.venv`, and create it again. |
| `Address already in use` | Port 8000 is taken. Run `serve --port 8001`, or `docker run -p 127.0.0.1:8001:8000 ...`. |
| "Upload both source and target metadata to start matching" | Finish cards 1 and 2 in **Project setup**. |
| "Could not find a column for TABLE_PHYSICAL_NAME" | The file needs a table name and a column name column. Rename the headers to `table_name` and `column_name`. |
| A document upload says "No usable content found" | S2T sheets need target/source table and column headers, glossaries need `term` and `equivalent`, and Slack exports need a `text` field per message. |
| The **AI review** box is greyed out | No `ANTHROPIC_API_KEY` when the server started, or you're a viewer on the project. |
| "Sign-in required" (401) | The server is in `proxy` mode but the request didn't come through the sign-in proxy. For single-user use, set `SCHEMA_COMPASS_AUTH=local`. |
| "Missing request header" (403) | Reload the page. API clients must send `X-Schema-Compass: 1` on POST and DELETE requests. |
| Everything scores low | The metadata probably lacks descriptions and business names. Check the quality report, and add a glossary. |
| The sample project is missing | It's only created when the workspace is empty. Select **New** and create any sample there. |

## Development

```bash
pip install -r requirements.txt -c requirements.lock
python -m unittest discover -s tests -v
python -m benchmarks.runner synthea_omop       # the independent benchmark
```

The code lives in [`schema_compass/`](schema_compass/): `engine.py` for matching, `advisor.py` for decisions and checks, `knowledge.py` for documents, `workspace.py` for projects, `security.py` for sign-in and roles, and `api.py` plus `static/` for the web app. Tests, a dependency scan, CodeQL and a Docker image check must pass before anything merges to `main`. See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[MIT](LICENSE). All organizations, products, people and conversations in `samples/` are fictional.
