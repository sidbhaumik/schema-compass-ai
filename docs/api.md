# Command line and API

## Command line

The CLI reads [`schema-compass.toml`](../schema-compass.toml), which points at the retail sample by default. Edit it to use your own CSV files, a Snowflake export table (`type = "snowflake"`, `connection`, `table`) or Unity Catalog (`type = "databricks"`, `profile`, `catalogs`, `warehouse_id`). Install the connector extras first with `pip install -r requirements-connectors.txt`.

```bash
python -m schema_compass.cli match orders                       # best source table
python -m schema_compass.cli match orders order_total_amount    # best source column
python -m schema_compass.cli map shipments --output s2t.csv     # draft S2T sheet for a whole table
python -m schema_compass.cli evaluate --gold your_labels.csv    # accuracy against your labeled fields
python -m schema_compass.cli export-approved approved.csv       # decided fields as an S2T sheet
python -m schema_compass.cli harvest-databricks --profile my-profile --catalog my_catalog target.csv
python -m schema_compass.cli serve                              # the web app (see configuration.md)
```

Add `--rerank` to `match` or `map` for AI review.

## REST API

The web app's API is scoped to projects. Interactive docs are at **http://127.0.0.1:8000/docs** while the server runs.

**Every POST and DELETE request must send the header `X-Schema-Compass: 1`.** This is CSRF protection. Behind a sign-in proxy, requests also carry the user's identity; see [deploy.md](deploy.md).

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` / `POST` | `/api/projects` | List or create projects |
| `GET` / `DELETE` | `/api/projects/{id}` | Project details and stats, or delete (owners) |
| `GET` | `/api/projects/{id}/backup.zip` | The whole project as one file (owners) |
| `POST` | `/api/backups/restore` | Create a new project from a backup (multipart `file`, up to 100 MB); the caller becomes its owner |
| `GET` | `/api/deleted-projects` | Deleted projects the caller owns |
| `POST` | `/api/deleted-projects/{id}/restore` | Bring back a deleted project (owners) |
| `POST` | `/api/projects/{id}/metadata/{source\|target}` | Upload metadata (multipart `file`, optional `platform`) and get a quality report, with `stale_decisions`: how many recorded decisions the new metadata no longer supports |
| `GET` | `/api/projects/{id}/unity/catalogs`, `.../unity/schemas?catalog=` | Unity Catalog catalogs, and a catalog's schemas with table counts, that the person can see (owners) |
| `POST` | `/api/projects/{id}/unity/{source\|target}` | `{"catalog", "schemas", "keep_others"}` imports metadata, or `{"refresh": true}` reads the same schemas again (owners). Returns the quality report with `changes`, `skipped_tables` (tables Databricks lists no columns for) and `stale_decisions`. If tables would be removed it saves nothing and returns `needs_confirmation`; send it again with `"confirm": true` |
| `GET` / `POST` / `DELETE` | `/api/projects/{id}/knowledge` | Search, add or remove reference documents, including glossaries |
| `GET` | `/api/projects/{id}/suggest?q=&table=&side=target` | Typeahead for tables and columns, on the target side (default) or `side=source` |
| `POST` | `/api/projects/{id}/match` | `{"table": ..., "column": ..., "rerank": false}` returns the decision, advice, trace, candidates and evidence, plus `recorded`: the reviewer decision on record, if any |
| `POST` | `/api/projects/{id}/map-table` | Map every column of a table (also `GET .../map-table.csv?table=` or `.xlsx`, with recorded decisions and reviewer dropdowns) |
| `POST` | `/api/projects/{id}/bulk` | Upload a list of target fields; returns rows and an export name, downloadable at `GET .../exports/{name}.csv` or `.xlsx` |
| `POST` / `GET` | `/api/projects/{id}/feedback` | Record or list decisions. A decision is `approved`, `rejected`, `needs_research` or `no_source` (no source fields), with optional `mapping_type`, `transformation` and `extra_sources` (`["table.column"]`). Tables and columns are checked against the project's metadata. `GET .../approved.csv` exports every decided field as an S2T sheet; `GET .../approved.xlsx` adds a progress summary and one sheet per target table. `match.recorded.problems` lists what changed in the metadata since the decision |
| `POST` | `/api/projects/{id}/feedback/batch` | `{"decisions": [...]}`, up to 500; all are checked first, and nothing is saved if any is invalid |
| `POST` | `/api/projects/{id}/decisions/import` | Record decisions from a reviewed mapping sheet (multipart `file`); returns counts and row errors |
| `GET` | `/api/projects/{id}/progress?table=` | Mapped / no source / needs research / to do counts per target table, or each column's decision (with `problems`) for one table |
| `GET` | `/api/projects/{id}/source-usage?table=` | Source tables with how many columns feed a target field, or one table's columns (with profiles) and the target fields each feeds. `GET .../source-usage.csv` lists every source column with each use |
| `GET` | `/api/projects/{id}/discussion?table=&column=` | A target field's comments and assignee (also returned by `match` as `discussion`) |
| `POST` | `/api/projects/{id}/comments` | `{"target_table", "target_column", "body", "author"}` adds a comment (reviewers). Behind sign-in the author is always the signed-in user |
| `POST` | `/api/projects/{id}/assign` | `{"target_table", "target_column", "assignee", "by"}` assigns a field; an empty assignee clears it. Behind sign-in, assignees are email addresses |
| `GET` | `/api/projects/{id}/notifications` | Where notifications go: the webhook's host and last four characters (never the URL), the events sent, whether email is on and available, and recent deliveries (owners) |
| `PUT` | `/api/projects/{id}/notifications` | `{"webhook", "events", "email"}` saves them (owners). Leave `webhook` out (or `null`) to keep the saved one, or send `""` to remove it. `events` is any of `assigned`, `comment`, `signoff`, `recheck`, `checks` |
| `POST` | `/api/projects/{id}/notifications/test` | Posts a test message to the webhook now; 400 with the reason if it fails (owners) |
| `GET` | `/api/projects/{id}/assigned?to=&include_done=false` | Assigned fields still open (or all), optionally one person's, with status and latest comment |
| `POST` / `DELETE` | `/api/projects/{id}/profiles/{source\|target}` | Upload (multipart `file`) or remove column profiles (owners); returns how many columns matched |
| `GET` | `/api/projects/{id}/table-rules?table=` | A target table's driving table, joins, filters, key columns and duplicate rule, with a suggested start when none are saved and warnings about what the draft SQL can't do yet |
| `PUT` | `/api/projects/{id}/table-rules` | Save a target table's rules (reviewer). Earlier versions are kept |
| `GET` | `/api/projects/{id}/checks?table=` | A table's data checks: whether they can run (and why not), the query, the latest run with each rule's count of rows breaking it, whether the rules changed since, and the last ten runs |
| `POST` | `/api/projects/{id}/checks` | `{"target_table"}` runs the checks on the loaded Databricks table now and returns the same view (reviewers). 409 when checks are off or there's nothing to check, 502 with the warehouse's message when the query fails |
| `GET` | `/api/projects/{id}/load-sql?table=&download=false` | A draft load query for a target table, with row-count and duplicate-key checks, as text (or a `.sql` download) |
| `GET` | `/api/projects/{id}/dbt.zip?table=` | A dbt project (zip) with a model, sources and tests for one target table, or for every table with something to draft when `table` is left out. `X-Models` and `X-Left-Out` headers give the counts; 409 when nothing is approved yet |
| `GET` | `/api/projects/{id}/value-map?table=&column=` | A field's value mapping (source values and the target value each becomes, and what happens to other values), the source column it reads, and example values from the source profile not yet listed |
| `PUT` | `/api/projects/{id}/value-map` | Save a field's value mapping (reviewer). An empty list removes it; earlier versions are kept |
| `POST` | `/api/projects/{id}/value-map/import` | Replace a field's value mapping from a CSV or Excel file with `source_value` and `target_value` columns (multipart: `table`, `column`, `file`) |
| `GET` | `/api/projects/{id}/value-map.csv?table=&column=` | A field's value mapping as CSV |
| `GET` | `/api/projects/{id}/quality-rules?table=&column=` | A field's data quality rules (required, unique, allowed values, pattern, minimum, maximum, maximum length, note), rules its source profile or value mapping suggests, and warnings such as a required field nothing fills yet |
| `PUT` | `/api/projects/{id}/quality-rules` | Save a field's data quality rules (reviewer). Saving none clears them; earlier versions are kept |
| `GET` | `/api/projects/{id}/signoffs?table=` | A table's signed-off versions, whether the mapping changed since the latest (with each change described), what stops a sign-off, and whether you may sign off |
| `POST` | `/api/projects/{id}/signoffs` | Sign off a table as its next version (owner). Every field must be settled and none need rechecking |
| `GET` | `/api/projects/{id}/signoffs/compare?table=&version=&to=` | What changed between a signed-off version (default the latest) and another version (default the current mapping) |
| `GET` | `/api/projects/{id}/signoffs/{version}.xlsx?table=` | A signed-off version as Excel: sign-off details and rules, then every field as frozen |
| `GET` | `/api/projects/{id}/profile-sql?table=&side=source` | A Snowflake or Databricks query that profiles every column of a table, as text |
| `GET` | `/api/projects/{id}/stale` | Recorded decisions the current metadata no longer supports: a target or source column dropped or renamed, or a data type changed |
| `GET` | `/api/projects/{id}/sources?q=` | Search source columns by name, business name, description or table |
| `POST` | `/api/projects/{id}/members`, `/api/projects/{id}/visibility` | Manage sharing (owners, `proxy` mode) |
| `GET` | `/api/projects/{id}/audit` | Activity log (owners) |
| `GET` / `POST` | `/api/samples`, `/api/samples/{id}/projects`, `/api/samples/{id}.zip` | List samples, create a project from one, or download its files |
| `GET` | `/healthz`, `/api/config` | Health check; version, sign-in mode, AI review and embedding status, and the signed-in user |
