"""Build the Synthea -> OMOP CDM v5.4 benchmark from pinned, Apache-2.0 sources.

    python -m benchmarks.synthea_omop.build

Downloads three public inputs at fixed commits and writes `data/`:

* source_metadata.csv  Synthea v3.2 CSV tables (column names and types from ETL-Synthea's DDL;
                       Synthea publishes no licensed column descriptions, so there are none)
* target_metadata.csv  OMOP CDM v5.4 fields for the 16 mapped tables (types and user guidance)
* gold.csv             the expert field mappings from ETL-Synthea's documentation, one row per
                       target field, with every acceptable source column and a category

The generated files are committed so the benchmark runs offline; rerun this script only to
move to newer upstream versions (update the pinned commits below).
"""
from __future__ import annotations

import csv
import io
import re
import urllib.request
from collections import defaultdict
from pathlib import Path

ETL_SYNTHEA = ("OHDSI/ETL-Synthea", "9ee6eb1b933c70af7b80711332aa92327af1f7c5")
CDM = ("OHDSI/CommonDataModel", "b90ae94430e9a266891890a549ac188137fd7f00")
SYNTHEA_DDL = "inst/sql/sql_server/synthea_version/v320/create_synthea_tables.sql"
CDM_FIELDS = "inst/csv/OMOP_CDMv5.4_Field_Level.csv"
VIGNETTES = ["care_site", "condition_occurrence", "cost", "death", "device_exposure", "drug_exposure",
             "location", "measurement", "observation", "observation_period", "payer_plan_period", "person",
             "procedure_occurrence", "provider", "visit_detail", "visit_occurrence"]
DATA = Path(__file__).parent / "data"
# Corrections to clear mistakes in the upstream documentation, applied transparently and
# listed in data/SOURCES.md: (OMOP table, field, section source table, documented, corrected, why)
ERRATA = [
    ("measurement", "visit_occurrence_id", "observations", "code", "encounter",
     "the logic says to look up the visit, which needs the encounter id; the procedures section of the same page uses encounter"),
    ("measurement", "visit_detail_id", "observations", "code", "encounter",
     "same as visit_occurrence_id"),
]
FIELDS = ["PLATFORM", "TABLE_PHYSICAL_NAME", "TABLE_LOGICAL_NAME", "TABLE_DESCRIPTION", "COLUMN_PHYSICAL_NAME",
          "COLUMN_LOGICAL_NAME", "COLUMN_DESCRIPTION", "COLUMN_DATATYPE", "COLUMN_LENGTH"]
SOURCE_PREFIX = "synthea.csv."   # source tables are named synthea.csv.<table>
TARGET_PREFIX = "omop.cdm."       # target tables are named omop.cdm.<table>


def fetch(repo: tuple[str, str], path: str) -> str:
    url = f"https://raw.githubusercontent.com/{repo[0]}/{repo[1]}/{path}"
    with urllib.request.urlopen(url, timeout=60) as response:
        return response.read().decode("utf-8")


def parse_ddl(sql: str) -> dict[str, list[tuple[str, str, int | None]]]:
    """Synthea tables -> [(column, type, length)] from the CREATE TABLE statements."""
    tables = {}
    for name, body in re.findall(r"create table @synthea_schema\.(\w+)\s*\((.*?)\);", sql, re.S | re.I):
        columns = []
        for line in body.splitlines():
            match = re.match(r'\s*"?(\w+)"?\s+([a-z]+(?:\s*\(\s*\d+(?:\s*,\s*\d+)?\s*\))?)', line, re.I)
            if match:
                dtype = re.sub(r"\s+", "", match.group(2)).upper()
                length = re.search(r"VARCHAR\((\d+)\)", dtype)
                columns.append((match.group(1).lower(), dtype, int(length.group(1)) if length else None))
        tables[name.lower()] = columns
    return tables


def section_tables(heading: str, known: set[str]) -> list[str]:
    """'Reading from Synthea tables conditions.csv, claims.csv (v3.0.0)' -> ['conditions', 'claims']."""
    names = re.findall(r"([A-Za-z_]+)\.csv", heading)
    return [n.lower() for n in names if n.lower() in known]


def parse_vignette(text: str, known: dict[str, list]) -> list[dict]:
    """Rows of (target field, source cell, logic, the section's source tables)."""
    rows, tables = [], []
    for line in text.splitlines():
        if line.startswith("## "):
            tables = section_tables(line, set(known))
            continue
        if not line.startswith("|") or line.startswith("| Destination") or set(line) <= set("|- "):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 3 and cells[0]:
            rows.append(dict(field=cells[0].lower(), source=cells[1], logic=cells[2], tables=list(tables)))
    return rows


def resolve_sources(cell: str, tables: list[str], known: dict[str, list]) -> list[tuple[str, str]]:
    """Turn a source cell into concrete (table, column) pairs that exist in the Synthea DDL.

    Handles several columns in one cell ("race  ethnicity"), version notes
    ("date (v2.7.0) start (v3.0.0)"), qualified names ("encounters.provider") and the
    ETL's staging table all_visits, whose ids come from each event table's encounter column.
    Constants written in the source column ("cast(null as varchar)") resolve to nothing."""
    cleaned = re.sub(r"\(v[\d.]+\)", " ", cell)
    tokens = [t for t in re.split(r"[\s,]+", cleaned) if t]
    found: list[tuple[str, str]] = []
    for token in tokens:
        token = token.strip("`'\"").lower()
        if token.startswith("all_visits."):
            found += [(t, "encounter") for t in tables if any(c[0] == "encounter" for c in known[t])]
            continue
        table, _, column = token.rpartition(".")
        candidates = [table] if table in known else tables
        for t in candidates:
            if any(c[0] == column for c in known[t]):
                found.append((t, column))
    return sorted(set(found))


def category(field: str, sources: list, logic: str) -> str:
    if not sources:
        return "generated_key" if "autogenerat" in logic.lower() else "no_source"
    if field.endswith("_concept_id"):
        return "vocabulary_lookup"
    return "transformed" if logic.strip() else "direct"


def build():
    ddl = parse_ddl(fetch(ETL_SYNTHEA, SYNTHEA_DDL))
    cdm_rows = list(csv.DictReader(io.StringIO(fetch(CDM, CDM_FIELDS))))
    DATA.mkdir(parents=True, exist_ok=True)

    with open(DATA / "source_metadata.csv", "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        for table, columns in sorted(ddl.items()):
            for column, dtype, length in columns:
                writer.writerow(dict(PLATFORM="DATABRICKS", TABLE_PHYSICAL_NAME=SOURCE_PREFIX + table,
                                     TABLE_LOGICAL_NAME="", TABLE_DESCRIPTION="", COLUMN_PHYSICAL_NAME=column,
                                     COLUMN_LOGICAL_NAME="", COLUMN_DESCRIPTION="", COLUMN_DATATYPE=dtype,
                                     COLUMN_LENGTH=length or ""))

    targets = defaultdict(list)
    for row in cdm_rows:
        if row["cdmTableName"].lower() in VIGNETTES:
            targets[row["cdmTableName"].lower()].append(row)
    with open(DATA / "target_metadata.csv", "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        for table in VIGNETTES:
            for row in targets[table]:
                guidance = (row.get("userGuidance") or "").strip()
                guidance = "" if guidance == "NA" else re.sub(r"\s+", " ", guidance)
                writer.writerow(dict(PLATFORM="SNOWFLAKE", TABLE_PHYSICAL_NAME=TARGET_PREFIX + table,
                                     TABLE_LOGICAL_NAME=table.replace("_", " ").title(), TABLE_DESCRIPTION="",
                                     COLUMN_PHYSICAL_NAME=row["cdmFieldName"].lower(), COLUMN_LOGICAL_NAME="",
                                     COLUMN_DESCRIPTION=guidance, COLUMN_DATATYPE=row["cdmDatatype"].upper(),
                                     COLUMN_LENGTH=""))

    fields: dict[tuple[str, str], dict] = {}
    table_sources: dict[str, set[str]] = defaultdict(set)
    for name in VIGNETTES:
        for row in parse_vignette(fetch(ETL_SYNTHEA, f"vignettes/{name}.Rmd"), ddl):
            for table, field, section, documented, corrected, _ in ERRATA:
                if (name, row["field"]) == (table, field) and section in row["tables"] and row["source"] == documented:
                    row["source"] = corrected
            table_sources[name].update(row["tables"])
            entry = fields.setdefault((name, row["field"]), dict(sources=set(), logic=[]))
            entry["sources"].update(resolve_sources(row["source"], row["tables"], ddl))
            if row["logic"]:
                entry["logic"].append(row["logic"])
    target_fields = {(t, r["cdmFieldName"].lower()) for t in VIGNETTES for r in targets[t]}

    with open(DATA / "gold.csv", "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["target_table", "target_column", "category", "acceptable_sources", "etl_logic"])
        for table in VIGNETTES:
            writer.writerow([TARGET_PREFIX + table, "", "table",
                             "|".join(SOURCE_PREFIX + t for t in sorted(table_sources[table])), ""])
            for (t, field), entry in sorted(fields.items()):
                if t != table or (t, field) not in target_fields:
                    continue  # skip fields not in CDM v5.4 (older names in the docs)
                logic = " / ".join(dict.fromkeys(entry["logic"]))[:300]
                sources = sorted(entry["sources"])
                writer.writerow([TARGET_PREFIX + t, field, category(field, sources, logic),
                                 "|".join(f"{SOURCE_PREFIX}{s}.{c}" for s, c in sources), logic])

    (DATA / "SOURCES.md").write_text(f"""# Data sources and attribution

Generated by `benchmarks/synthea_omop/build.py`. Do not edit by hand.

| File | Derived from | Commit | License |
| --- | --- | --- | --- |
| `source_metadata.csv` | [{ETL_SYNTHEA[0]}](https://github.com/{ETL_SYNTHEA[0]}) `{SYNTHEA_DDL}` (Synthea v3.2 table definitions) | `{ETL_SYNTHEA[1][:7]}` | Apache-2.0 |
| `target_metadata.csv` | [{CDM[0]}](https://github.com/{CDM[0]}) `{CDM_FIELDS}` | `{CDM[1][:7]}` | Apache-2.0 |
| `gold.csv` | [{ETL_SYNTHEA[0]}](https://github.com/{ETL_SYNTHEA[0]}) `vignettes/*.Rmd` (field-level ETL documentation) | `{ETL_SYNTHEA[1][:7]}` | Apache-2.0 |

## Corrections

Clear mistakes in the upstream documentation are corrected and listed here; everything else is kept as written.

{chr(10).join(f"- `{t}.{f}` (from `{sec}.csv`): documented source `{d}`, corrected to `{c}`. Reason: {why}." for t, f, sec, d, c, why in ERRATA)}

Synthea is © The MITRE Corporation; ETL-Synthea and the OMOP Common Data Model are maintained by
OHDSI (Observational Health Data Sciences and Informatics). These derived files reorganize the
upstream content into Schema Compass's metadata contract and an answer key; no patient data is included.
""", encoding="utf-8")
    return ddl, targets, fields


if __name__ == "__main__":
    ddl, targets, fields = build()
    print(f"source tables: {len(ddl)}, target tables: {len(targets)}, documented fields: {len(fields)}")
