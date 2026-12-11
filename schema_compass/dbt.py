"""Export approved mappings as a dbt project: one model per target table, its sources, and tests from the
data quality rules. Like Draft SQL it is a draft for engineers to finish, never run by Schema Compass."""
from __future__ import annotations

import io
import json
import re
import zipfile
from datetime import date

from .catalog import Catalog, Table
from .feedback import display_table
from .quality import _bound_literal
from .table_rules import build_query, draft_notes
from .text import type_family
from .value_maps import literal

FOLDER = "schema_compass_dbt"
JINJA = re.compile(r"\{[{%#]")

MACROS = """\
{#- Generic tests written by Schema Compass. Each returns the rows that break the rule, so 0 rows passes. -#}

{% test schema_compass_not_blank(model, column_name) %}
select {{ column_name }} from {{ model }}
where trim({{ column_name }}) = ''
{% endtest %}

{% test schema_compass_pattern(model, column_name, pattern) %}
{%- set quoted = "'" ~ (pattern | replace("'", "''")) ~ "'" -%}
select {{ column_name }} from {{ model }}
where {{ column_name }} is not null
{%- set whole = "'^(" ~ (pattern | replace("'", "''")) ~ ")$'" -%}
{#- Spark joins adjacent literals ('a''b' is ab), so it escapes with backslashes instead. -#}
{%- set spark_whole = "'^(" ~ (pattern | replace("\\\\", "\\\\\\\\") | replace("'", "\\\\'")) ~ ")$'" -%}
{%- if target.type in ('databricks', 'spark') %}
  and not (cast({{ column_name }} as string) rlike {{ spark_whole }})
{%- elif target.type == 'duckdb' %}
  and not regexp_full_match(cast({{ column_name }} as varchar), {{ quoted }})
{%- elif target.type in ('postgres', 'redshift') %}
  and not (cast({{ column_name }} as varchar) ~ {{ whole }})
{%- else %}
  and not regexp_like(cast({{ column_name }} as varchar), {{ quoted }})
{%- endif %}
{% endtest %}

{% test schema_compass_range(model, column_name, min_value=none, max_value=none) %}
select {{ column_name }} from {{ model }}
where 1 = 0
{%- if min_value is not none %} or {{ column_name }} < {{ min_value }}{% endif %}
{%- if max_value is not none %} or {{ column_name }} > {{ max_value }}{% endif %}
{% endtest %}

{% test schema_compass_max_length(model, column_name, max_length) %}
select {{ column_name }} from {{ model }}
where length(cast({{ column_name }} as {{ 'string' if target.type in ('databricks', 'spark') else 'varchar' }}))
  > {{ max_length }}
{% endtest %}

{% test schema_compass_unique_key(model, columns) %}
{%- set keys = [] -%}
{%- for c in columns %}{% do keys.append(adapter.quote(c) if c != c | upper else c) %}{% endfor -%}
select {{ keys | join(', ') }}, count(*) as rows_with_this_key
from {{ model }}
group by {{ keys | join(', ') }}
having count(*) > 1
{% endtest %}
"""


def _plain(text: str | None) -> str:
    """User text made safe for dbt, which renders descriptions and SQL as Jinja."""
    return JINJA.sub(lambda m: m.group(0)[0] + " " + m.group(0)[1], text or "")


def _q(value) -> str:
    """A YAML scalar. JSON strings are valid YAML, so quoting is always exact."""
    return json.dumps(value, ensure_ascii=False)


def _jinja_str(text: str) -> str:
    return "'" + text.replace("\\", "\\\\").replace("'", "\\'") + "'"


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9_]+", "_", text.lower()).strip("_") or "x"


def source_parts(name: str) -> tuple[str, str | None, str | None, str]:
    """dbt source name, database, schema and table for "db.schema.table", "schema.table" or "table"."""
    parts = display_table(name).split(".")
    table, schema = parts[-1], parts[-2] if len(parts) > 1 else None
    database = ".".join(parts[:-2]) or None
    return _slug("_".join(p for p in (database, schema) if p) or "default"), database, schema, table


def model_names(targets: list[Table]) -> dict[str, str]:
    """Target table id -> model name. Short names, prefixed with the schema when two tables share one."""
    short = [_slug(t.short_name) for t in targets]
    names = {}
    for table, name in zip(targets, short):
        if short.count(name) > 1:
            name = _slug(display_table(table.name).replace(".", "_"))
        names[table.id] = name
    return names


def _column_tests(rules: dict, data_type: str | None, quoted: bool,
                  platform: str = "SNOWFLAKE") -> tuple[list, list[str]]:
    """dbt tests for one field, and notes on rules a test couldn't carry."""
    tests, skipped = [], []
    family = type_family(data_type)
    if rules.get("required"):
        tests.append("not_null")
        if family == "TEXT":
            tests.append("schema_compass_not_blank")
    if rules.get("unique"):
        tests.append("unique")
    if rules.get("allowed"):
        values = [literal(v, data_type, platform) for v in rules["allowed"]]
        if any(JINJA.search(v) for v in values):
            skipped.append("allowed values (they contain { characters dbt would read as Jinja)")
        else:
            tests.append({"accepted_values": {"values": values, "quote": False}})
    if rules.get("pattern"):
        if JINJA.search(rules["pattern"]):
            skipped.append("pattern (it contains { characters dbt would read as Jinja)")
        else:
            tests.append({"schema_compass_pattern": {"pattern": rules["pattern"]}})
    if rules.get("min") or rules.get("max"):
        bounds = {}
        if rules.get("min"):
            bounds["min_value"] = _bound_literal(rules["min"], data_type, platform)
        if rules.get("max"):
            bounds["max_value"] = _bound_literal(rules["max"], data_type, platform)
        tests.append({"schema_compass_range": bounds})
    if rules.get("max_length"):
        tests.append({"schema_compass_max_length": {"max_length": rules["max_length"]}})
    return tests, skipped


def _yaml_test(test, indent: str) -> list[str]:
    if isinstance(test, str):
        return [f"{indent}- {test}"]
    (name, args), = test.items()
    lines = [f"{indent}- {name}:", f"{indent}    arguments:"]
    for key, value in args.items():
        if isinstance(value, list):
            lines.append(f"{indent}      {key}: [{', '.join(_q(v) for v in value)}]")
        else:
            lines.append(f"{indent}      {key}: {_q(value)}")
    return lines


def build_model(target: Table, name: str, rules: dict | None, statuses: dict, source: Catalog,
                value_maps: dict | None, quality: dict | None) -> dict:
    """One model: its SQL, the sources it reads, its schema.yml entry, and notes for the README."""
    refs: dict[str, str] = {}

    def table_ref(table_id: str) -> str:
        token = f"\x00{len(refs)}\x00"
        refs[token] = table_id
        return token

    plan = build_query(target, rules, statuses, source, value_maps, table_ref=table_ref)
    sql, used = _plain(plan["query"]), []
    for token, table_id in refs.items():
        found = source.tables and next((t for t in source.tables if t.id == table_id or t.name == table_id), None)
        full = found.name if found else display_table(table_id)
        src, _, _, table = source_parts(full)
        sql = sql.replace(token, f"{{{{ source({_jinja_str(src)}, {_jinja_str(table)}) }}}}")
        used.append((full, found))
    counts = plan["counts"]
    todo = sum(line.count("TODO") for line in sql.splitlines())
    header = [f"-- Loads {target.name}. Written by Schema Compass on {date.today().isoformat()} from the approved "
              "mappings and table rules.",
              "-- It is a draft: read every line marked TODO, then run dbt build to load it and run its tests.",
              f"-- Fields: {counts['mapped']} mapped, {counts['no_source']} with no source, {counts['open']} still "
              f"open. {todo} TODO{'s' if todo != 1 else ''}."]
    header += [_plain(line) for line in draft_notes(target, plan, statuses, quality)]
    model_sql = "{{ config(materialized='table') }}\n\n" + "\n".join(header) + "\n\n" + sql.rstrip() + "\n"

    q, skipped = plan["q"], []
    description = f"Loads {target.name}." + (f" {target.description}" if target.description else "")
    lines = [f"  - name: {name}", f"    description: {_q(_plain(description))}"]
    keys = [k for k in plan["rules"].get("key_columns") or [] if target.column(k)]
    if keys:
        lines += ["    data_tests:"] + _yaml_test({"schema_compass_unique_key": {"columns": keys}}, "      ")
    lines.append("    columns:")
    for column in target.columns:
        quoted = q(column.name) != column.name
        lines.append(f"      - name: {_q(column.name)}")
        text = column.description or column.logical_name
        if text:
            lines.append(f"        description: {_q(_plain(text))}")
        if column.data_type:
            lines.append(f"        data_type: {_q(column.data_type)}")
        if quoted:
            lines.append("        quote: true")
        tests, missed = _column_tests((quality or {}).get((target.id, column.name)) or {}, column.data_type, quoted,
                                       plan["platform"])
        skipped += [f"{column.name}: {m}" for m in missed]
        if tests:
            lines.append("        data_tests:")
            for test in tests:
                lines += _yaml_test(test, "          ")
    return dict(name=name, target=target.name, sql=model_sql, yaml=lines, sources=used, todo=todo,
                skipped=skipped, counts=counts)


def sources_yaml(models: list[dict]) -> str:
    groups: dict[str, dict] = {}
    for model in models:
        for full, found in model["sources"]:
            src, database, schema, table = source_parts(full)
            group = groups.setdefault(src, dict(database=database, schema=schema, tables={}))
            group["tables"].setdefault(table, found)
    lines = ["version: 2", "", "sources:"]
    for src, group in sorted(groups.items()):
        lines.append(f"  - name: {src}")
        if group["database"]:
            lines.append(f"    database: {_q(group['database'])}")
        lines.append(f"    schema: {_q(group['schema'] or 'TODO_schema')}")
        lines.append("    tables:")
        for table, found in sorted(group["tables"].items()):
            lines.append(f"      - name: {_q(table)}")
            text = found and (found.description or found.logical_name)
            if text:
                lines.append(f"        description: {_q(_plain(text))}")
    return "\n".join(lines) + "\n"


def readme(project: str, models: list[dict], left_out: list[tuple[str, str]]) -> str:
    rows = "\n".join(f"| `{m['name']}` | {m['target']} | {m['counts']['mapped']} mapped, {m['counts']['open']} open "
                     f"| {m['todo']} |" for m in models)
    out = [f"# dbt export from Schema Compass: {project}", "",
           f"Written on {date.today().isoformat()} from the approved mappings, table rules, value mappings and data "
           "quality rules. Like Draft SQL, it's a starting point for engineers: search the models for `TODO` before "
           "running anything.", "",
           "| Model | Loads | Fields | TODOs |", "| --- | --- | --- | --- |", rows, "",
           "## Use it", "",
           "- **On its own:** set `profile:` in `dbt_project.yml` to a profile in your `profiles.yml`, then run "
           "`dbt build`. It needs dbt 1.10 or later with the Snowflake or Databricks adapter.",
           "- **In an existing project:** copy `models/schema_compass/` and `macros/schema_compass_tests.sql` into it.",
           "- **Where tables land:** each model builds a table named after the model in your target schema. Set "
           "`schema` or `alias` in the model's `config()` to load the real target table.", "",
           "## What's in it", "",
           "- `models/schema_compass/<model>.sql`: the load query. Approved source columns, load rules, value "
           "mappings (as `CASE` expressions), joins, filters and dedupe come from Schema Compass.",
           "- `models/schema_compass/sources.yml`: every source table the models read.",
           "- `models/schema_compass/schema.yml`: model and column descriptions from the target metadata, and tests "
           "from the data quality rules: required becomes `not_null` (and `schema_compass_not_blank` for text), unique "
           "becomes `unique`, allowed values become `accepted_values`, and pattern, range and maximum length use the "
           "generic tests in `macros/schema_compass_tests.sql`. A table's key columns become "
           "`schema_compass_unique_key`.", ""]
    skipped = [s for m in models for s in m["skipped"]]
    if skipped:
        out += ["## Rules not turned into tests", ""] + [f"- {s}" for s in skipped] + [""]
    if left_out:
        out += ["## Tables left out", ""] + [f"- {name}: {why}" for name, why in left_out] + [""]
    return "\n".join(out)


def export(project: str, targets: list[Table], table_rules: dict, statuses: dict, source: Catalog,
           value_maps: dict | None, quality: dict | None) -> tuple[bytes, list[dict], list[tuple[str, str]]]:
    """A zip of the dbt project. Tables with nothing to draft yet are listed in its README instead."""
    names, models, left_out = model_names(targets), [], []
    for target in targets:
        saved = table_rules.get(target.id)
        try:
            models.append(build_model(target, names[target.id], saved["rules"] if saved else None, statuses, source,
                                      value_maps, quality))
        except ValueError as error:
            left_out.append((target.name, str(error)))
    if not models:
        raise ValueError(left_out[0][1] if len(left_out) == 1 else
                         "Nothing to export yet: approve a mapping or set the table rules for a table first.")
    schema = ["version: 2", "", "models:"]
    for model in models:
        schema += model["yaml"]
    files = {
        "dbt_project.yml": f"name: {_slug(project)[:60] or 'schema_compass'}_mappings\nversion: \"1.0.0\"\n"
                           "config-version: 2\n# Set this to a profile in your profiles.yml.\nprofile: schema_compass\n"
                           "model-paths: [\"models\"]\nmacro-paths: [\"macros\"]\n",
        "README.md": readme(project, models, left_out),
        "macros/schema_compass_tests.sql": MACROS,
        "models/schema_compass/sources.yml": sources_yaml(models),
        "models/schema_compass/schema.yml": "\n".join(schema) + "\n",
    }
    for model in models:
        files[f"models/schema_compass/{model['name']}.sql"] = model["sql"]
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path, text in files.items():
            archive.writestr(f"{FOLDER}/{path}", text)
    return buffer.getvalue(), models, left_out
