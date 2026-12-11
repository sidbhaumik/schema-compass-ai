"""Table-level mapping rules and the draft SQL built from them.

Field decisions say where each target column comes from. Table rules say how the source tables fit
together for one target table: the driving table, the joins, the filters, the key columns that identify
one row, and which row to keep when the key repeats. From both, ``load_sql`` writes a draft query in the
source platform's SQL, plus checks that compare row counts and find duplicate keys. Schema Compass never
runs it: owners and analysts run it where they have access, and fix what the draft marks TODO.
"""
from __future__ import annotations

import re
from datetime import date

from .catalog import Catalog, Column, Table
from .feedback import display_table
from .text import type_family
from .quality import check_columns
from .value_maps import case_expression, source_list, summary as map_summary

JOIN_TYPES = ("inner", "left", "full")
MAX_JOINS = 20
LIMITS = dict(on=1000, filters=2000, dedup_order=500, grain=300, notes=2000)
ALIAS = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
SQLISH = re.compile(r"[()|+*/=<>%-]|::|'|\b(case|cast|coalesce|concat|nullif|trim|upper|lower|substr|substring"
                    r"|round|iff|nvl|ifnull|to_date|to_timestamp|date_trunc|current_date|current_timestamp)\b", re.I)
SIMPLE = re.compile(r"[\w$.\"`]+|-?\d+(\.\d+)?")


def default_alias(table: Table) -> str:
    alias = re.sub(r"\W", "_", table.short_name)
    return alias if re.match(r"[A-Za-z_]", alias) else f"t_{alias}"


def _text(body: dict, key: str) -> str:
    value = " ".join(str(body.get(key) or "").split()) if key != "notes" else str(body.get(key) or "").strip()
    if len(value) > LIMITS[key]:
        raise ValueError(f"{key.replace('_', ' ').capitalize()} is limited to {LIMITS[key]} characters.")
    return value


def _alias(given: str, table: Table, taken: set[str]) -> str:
    alias = (given or "").strip() or default_alias(table)
    if not ALIAS.match(alias):
        raise ValueError(f"Alias '{alias}' should be letters, digits and underscores, starting with a letter.")
    if alias.casefold() in taken:
        raise ValueError(f"The alias {alias} is used twice. Give each table its own alias.")
    taken.add(alias.casefold())
    return alias


def normalize_rules(body: dict, source: Catalog, target: Table) -> dict:
    """Check rules against the metadata and store tables by id. Raises ValueError naming the problem."""
    if not str(body.get("driving_table") or "").strip():
        raise ValueError("Choose the driving table: the source table with one row per target row, or close to it.")
    try:
        driving = source.find_table(str(body["driving_table"]))
    except ValueError as error:
        raise ValueError(f"Driving table: {error}")
    taken: set[str] = set()
    rules = dict(driving_table=driving.id, driving_alias=_alias(body.get("driving_alias", ""), driving, taken))
    joins = [j for j in body.get("joins") or [] if str(j.get("table") or "").strip()]
    if len(joins) > MAX_JOINS:
        raise ValueError(f"At most {MAX_JOINS} joins.")
    rules["joins"] = []
    for number, join in enumerate(joins, 1):
        try:
            table = source.find_table(str(join["table"]))
        except ValueError as error:
            raise ValueError(f"Join {number}: {error}")
        kind = str(join.get("type") or "left").strip().lower()
        if kind not in JOIN_TYPES:
            raise ValueError(f"Join {number}: the type must be one of {', '.join(JOIN_TYPES)}.")
        on = " ".join(str(join.get("on") or "").split())
        if not on:
            raise ValueError(f"Join {number}: say how {table.short_name} joins, such as "
                             f"{rules['driving_alias']}.ID = {default_alias(table)}.ID.")
        if len(on) > LIMITS["on"]:
            raise ValueError(f"Join {number}: the condition is limited to {LIMITS['on']} characters.")
        rules["joins"].append(dict(table=table.id, alias=_alias(join.get("alias", ""), table, taken), type=kind, on=on))
    keys = []
    for name in body.get("key_columns") or []:
        if not str(name).strip():
            continue
        column = target.column(str(name))
        if column is None:
            raise ValueError(f"Key column '{name}' is not in {target.name}.")
        if column.name not in keys:
            keys.append(column.name)
    rules["key_columns"] = keys
    for key in ("filters", "dedup_order", "grain", "notes"):
        rules[key] = _text(body, key)
    if rules["dedup_order"] and not keys:
        raise ValueError("Choose the key columns that identify one row before saying which duplicate to keep.")
    return rules


def for_display(rules: dict | None) -> dict | None:
    """Rules with table names instead of ids, as people and sheets show them."""
    if not rules:
        return None
    return dict(rules, driving_table=display_table(rules["driving_table"]),
                joins=[dict(j, table=display_table(j["table"])) for j in rules["joins"]])


def join_text(rules: dict) -> str:
    return "\n".join(f"{j['type'].upper()} JOIN {display_table(j['table'])} AS {j['alias']} ON {j['on']}"
                     for j in rules["joins"])


# ------------------------------------------------------------------ SQL
def quoter(platform: str):
    if platform == "DATABRICKS":
        return lambda name: name if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) else \
            "`" + name.replace("`", "``") + "`"
    return lambda name: name if re.fullmatch(r"[A-Z_][A-Z0-9_$]*", name) else '"' + name.replace('"', '""') + '"'


def is_expression(text: str) -> bool:
    """Whether a reviewer's transformation reads as SQL rather than a sentence describing the rule."""
    text = text.strip()
    if not text:
        return False
    if SIMPLE.fullmatch(text):
        return True
    words = re.findall(r"[A-Za-z]{2,}", text)
    if text.endswith(".") or (len(words) > 10 and "(" not in text):
        return False
    return bool(SQLISH.search(text))


def needs_cast(source_type: str, target_type: str) -> bool:
    """Cast when the kind of value changes, or a decimal's precision or scale does. NUMBER(18,0) to BIGINT
    or VARCHAR(20) to STRING load as they are."""
    a, b = type_family(source_type), type_family(target_type)
    if not a or not b:
        return False
    if a != b:
        return True
    return a == "DECIMAL" and re.findall(r"\d+", source_type) != re.findall(r"\d+", target_type)


def _end(statement: str) -> str:
    """Close a statement, keeping the semicolon out of a trailing comment."""
    return statement + ("\n;" if "--" in statement.splitlines()[-1] else ";")


def _comment(text: str) -> str:
    return " ".join(str(text).split())[:200]


def _used_tables(statuses: dict, target: Table, source: Catalog) -> dict[str, list[str]]:
    """Source table id -> the target columns whose approved mapping reads from it."""
    used: dict[str, list[str]] = {}
    for column in target.columns:
        row = statuses.get((target.id, column.name))
        if not row or row["status"] != "mapped":
            continue
        refs = [row["source_table"]]
        for extra in filter(None, (row.get("extra_sources") or "").split("|")):
            try:
                refs.append(source.find_table(extra.rpartition(".")[0]).id)
            except ValueError:
                continue
        for ref in dict.fromkeys(filter(None, refs)):
            used.setdefault(ref, []).append(column.name)
    return used


def suggested_rules(statuses: dict, target: Table, source: Catalog) -> dict | None:
    """A starting point when no rules are saved: the table most mapped fields read from drives, and the
    other tables the mappings use are listed as joins still to describe."""
    used = _used_tables(statuses, target, source)
    if not used:
        return None
    ordered = sorted(used, key=lambda t: (-len(used[t]), t))
    tables = [source.find_table(t) for t in ordered if _find(source, t)]
    if not tables:
        return None
    taken = {default_alias(tables[0]).casefold()}
    joins = []
    for table in tables[1:]:
        alias = default_alias(table)
        while alias.casefold() in taken:
            alias += "_2"
        taken.add(alias.casefold())
        joins.append(dict(table=table.id, alias=alias, type="left", on=""))
    return dict(driving_table=tables[0].id, driving_alias=default_alias(tables[0]), joins=joins, key_columns=[],
                filters="", dedup_order="", grain="", notes="")


def _find(catalog: Catalog, ref: str) -> Table | None:
    try:
        return catalog.find_table(ref)
    except ValueError:
        return None


def _aliases_in(text: str) -> set[str]:
    text = re.sub(r"'[^']*'", "''", text)
    return {m.group(1) for m in re.finditer(r"(?<![\w.\"`])([A-Za-z_]\w*)\s*\.\s*[A-Za-z_\"`]", text)}


def rule_warnings(rules: dict | None, statuses: dict, target: Table, source: Catalog) -> list[str]:
    """What the draft SQL can't do yet with these rules: tables mappings use that nothing joins, and
    names the rules use that the metadata or the query doesn't have."""
    if not rules:
        return ["No table rules yet. Choose the driving table and the joins so the draft SQL can run."]
    warnings, aliases = [], {rules["driving_alias"].casefold()}
    joined = {rules["driving_table"]}
    if _find(source, rules["driving_table"]) is None:
        warnings.append(f"The driving table {display_table(rules['driving_table'])} is no longer in the source metadata.")
    for join in rules["joins"]:
        aliases.add(join["alias"].casefold())
        joined.add(join["table"])
        if _find(source, join["table"]) is None:
            warnings.append(f"The joined table {display_table(join['table'])} is no longer in the source metadata.")
        elif not join["on"]:
            warnings.append(f"Say how {display_table(join['table'])} joins.")
    for table_id, columns in _used_tables(statuses, target, source).items():
        if table_id not in joined:
            warnings.append(f"{len(columns)} mapped field{'s' if len(columns) != 1 else ''} "
                            f"({', '.join(columns[:3])}{'…' if len(columns) > 3 else ''}) read from "
                            f"{display_table(table_id)}, which isn't joined.")
    known = aliases | {display_table(t).casefold() for t in joined} | {display_table(t).split(".")[0].casefold()
                                                                         for t in joined}
    for where, text in [(f"The join to {display_table(j['table'])}", j["on"]) for j in rules["joins"]] + \
            [("The filter", rules["filters"]), ("The rule for duplicates", rules["dedup_order"])]:
        unknown = sorted(a for a in _aliases_in(text) if a.casefold() not in known)
        if unknown:
            warnings.append(f"{where} uses {', '.join(unknown)}, which isn't a table alias in the query.")
    for key in rules["key_columns"]:
        if target.column(key) is None:
            warnings.append(f"The key column {key} is no longer in {target.name}.")
        elif (statuses.get((target.id, key)) or {}).get("status") != "mapped":
            warnings.append(f"The key column {key} isn't mapped yet, so the duplicate check can't use it.")
    return warnings


def _source_column(source: Catalog, table_id: str, name: str) -> tuple[Table | None, Column | None]:
    table = _find(source, table_id)
    return table, (table.column(name) if table and name else None)


def _select_lines(target: Table, statuses: dict, source: Catalog, aliases: dict[str, str], q,
                  value_maps: dict | None = None, platform: str = "SNOWFLAKE") -> tuple[list, dict]:
    lines, counts, exprs, mapped_values = [], dict(mapped=0, no_source=0, open=0, check=0), {}, []
    for column in target.columns:
        row = statuses.get((target.id, column.name)) or {}
        status, kind = row.get("status", "todo"), row.get("mapping_type", "")
        rule, comment = (row.get("transformation") or "").strip(), ""
        null = f"CAST(NULL AS {column.data_type})" if column.data_type else "NULL"
        if status == "mapped":
            counts["mapped"] += 1
            table, col = _source_column(source, row["source_table"], row["source_column"])
            alias = aliases.get(row["source_table"]) or (default_alias(table) if table else
                                                          default_alias(Table(display_table(row["source_table"]))))
            ref = f"{alias}.{q(col.name if col else row['source_column'])}" if row["source_column"] else null
            value_map = (value_maps or {}).get((target.id, column.name))
            if rule and kind != "direct" and is_expression(rule):
                expr, comment = " ".join(rule.split()), f"{kind or 'transformed'}: check the rule as written"
                counts["check"] += 1
            elif rule and kind != "direct" and not value_map:
                expr, comment = ref, f"TODO {kind or 'transformed'}: {rule}"
                counts["check"] += 1
            else:
                expr = ref
            source_type = (col.data_type if col else None) or row.get("source_datatype") or ""
            if value_map:
                mapped_values.append((column.name, expr, value_map, source_type))
                expr = case_expression(expr, value_map, source_type, column.data_type, platform)
                comment = "; ".join(filter(None, (comment, f"value mapping: {map_summary(value_map)}")))
            elif column.data_type and source_type and needs_cast(source_type, column.data_type):
                expr = f"CAST({expr} AS {column.data_type})"
                comment = "; ".join(filter(None, (comment, f"{source_type} to {column.data_type}")))
            if row["source_table"] not in aliases:
                comment = "; ".join(filter(None, (comment, f"TODO join {display_table(row['source_table'])}")))
        elif status == "no_source":
            counts["no_source"] += 1
            if kind in ("constant", "generated", "derived") and rule and is_expression(rule):
                expr, comment = " ".join(rule.split()), f"no source, {kind}"
            elif kind in ("constant", "generated", "derived"):
                expr, comment = null, f"TODO {kind}" + (f": {rule}" if rule else "")
            else:
                expr, comment = null, "no source: not populated"
        else:
            counts["open"] += 1
            expr, comment = null, "TODO " + ("needs research" if status == "needs_research" else "not mapped yet")
        exprs[column.name] = expr
        lines.append((f"{expr} AS {q(column.name)}", _comment(comment)))
    return [f"    {text}{',' if i < len(lines) - 1 else ''}" + (f"  -- {note}" if note else "")
            for i, (text, note) in enumerate(lines)], dict(counts=counts, exprs=exprs, value_maps=mapped_values)


def build_query(target: Table, rules: dict | None, statuses: dict, source: Catalog, value_maps: dict | None = None,
                table_ref=display_table) -> dict:
    """The load query's parts. table_ref writes a source table's name (dbt models use source() calls)."""
    saved = bool(rules)
    rules = rules or suggested_rules(statuses, target, source)
    if not rules:
        raise ValueError(f"Nothing to draft yet for {target.name}: approve a mapping or set the table rules first.")
    driving = _find(source, rules["driving_table"])
    platform = driving.platform if driving else (source.tables[0].platform if source.tables else "SNOWFLAKE")
    q = quoter(platform)
    joins = [j for j in rules["joins"] if _find(source, j["table"])]
    aliases = {rules["driving_table"]: rules["driving_alias"]}
    for join in joins:
        aliases.setdefault(join["table"], join["alias"])
    select, built = _select_lines(target, statuses, source, aliases, q, value_maps, platform)
    counts = built["counts"]

    body = [f"FROM {table_ref(rules['driving_table'])} AS {rules['driving_alias']}"]
    for join in joins:
        on = join["on"] or "1 = 0  -- TODO: how does this table join? (matches nothing until then)"
        body.append(f"{join['type'].upper()} JOIN {table_ref(join['table'])} AS {join['alias']}\n    ON {on}")
    missing = [t for t in _used_tables(statuses, target, source) if t not in aliases]
    for table_id in missing:
        body.append(f"-- TODO: join {display_table(table_id)} (mapped fields read from it)")
    from_part = "\n".join(line for line in body if not line.startswith("--"))
    if rules["filters"]:
        body.append(f"WHERE {rules['filters']}")
    dedup = ""
    if rules["key_columns"] and rules["dedup_order"]:
        keys = ", ".join(built["exprs"][k] for k in rules["key_columns"] if k in built["exprs"])
        dedup = f"QUALIFY ROW_NUMBER() OVER (PARTITION BY {keys} ORDER BY {rules['dedup_order']}) = 1"
    query = "SELECT\n" + "\n".join(select) + "\n" + "\n".join(body) + (f"\n{dedup}" if dedup else "")
    return dict(saved=saved, rules=rules, platform=platform, q=q, query=query, from_part=from_part, built=built,
                counts=counts, body=body, select=select, dedup=dedup)


def draft_notes(target: Table, plan: dict, statuses: dict, quality: dict | None) -> list[str]:
    """Comment lines for the top of a draft: warnings, then the table's grain and notes."""
    rules, lines = plan["rules"], []
    for column in target.columns:
        required = (quality or {}).get((target.id, column.name), {}) or {}
        row = statuses.get((target.id, column.name)) or {}
        if required.get("required") and row.get("status") != "mapped" and not (
                row.get("status") == "no_source" and is_expression(row.get("transformation") or "")):
            lines.append(f"-- Warning: {column.name} is required but nothing fills it yet, so the quality check "
                         "will count every row.")
    if not plan["saved"]:
        lines.append("-- No table rules saved yet: FROM uses the table most mapped fields read from. Add the joins "
                     "under Table rules.")
    if rules["grain"]:
        lines.append(f"-- One row per: {_comment(rules['grain'])}")
    if rules["notes"]:
        lines += [f"-- Note: {_comment(line)}" for line in rules["notes"].splitlines() if line.strip()][:5]
    return lines


def load_sql(target: Table, rules: dict | None, statuses: dict, source: Catalog,
             value_maps: dict | None = None, quality: dict | None = None) -> str:
    """A draft load query in the source platform's SQL, followed by checks to run on its result."""
    plan = build_query(target, rules, statuses, source, value_maps)
    saved, rules, platform, q, query = plan["saved"], plan["rules"], plan["platform"], plan["q"], plan["query"]
    from_part, built, counts, body = plan["from_part"], plan["built"], plan["counts"], plan["body"]

    lang = "Databricks" if platform == "DATABRICKS" else "Snowflake"
    todo = sum(line.count("TODO") for line in query.splitlines())
    header = [f"-- Draft load query for {target.name}, written by Schema Compass on {date.today().isoformat()}.",
              f"-- {lang} SQL, run against the source. It is a draft: read every line marked TODO or check.",
              f"-- Fields: {counts['mapped']} mapped, {counts['no_source']} with no source, {counts['open']} still open. "
              f"{todo} TODO{'s' if todo != 1 else ''}."]
    header += draft_notes(target, plan, statuses, quality)

    load = "\n".join("    " + line for line in query.splitlines())
    joined = "\n".join(line for line in body if not line.startswith("--"))
    checks = ["", "-- " + "-" * 70,
              "-- Checks. Run each one once the draft looks right.", "",
              "-- 1. Rows in the driving table, before joins and filters.",
              f"SELECT COUNT(*) AS driving_rows FROM {display_table(rules['driving_table'])};", "",
              "-- 2. Rows after joins and filters. More than in check 1 means a join repeats rows.",
              _end(f"SELECT COUNT(*) AS joined_rows\n{joined}"), "",
              "-- 3. Rows the load produces.",
              f"WITH load AS (\n{load}\n)\nSELECT COUNT(*) AS load_rows FROM load;"]
    number = 4
    if rules["key_columns"]:
        keys = ", ".join(q(k) for k in rules["key_columns"])
        checks += ["", f"-- {number}. Key values that appear more than once. This should return no rows.",
                   f"WITH load AS (\n{load}\n)\nSELECT {keys}, COUNT(*) AS copies FROM load\nGROUP BY {keys}\n"
                   "HAVING COUNT(*) > 1\nORDER BY copies DESC\nLIMIT 20;"]
        number += 1
    for name, ref, value_map, source_type in built["value_maps"]:
        where = [f"({rules['filters']})"] if rules["filters"] else []
        where += [f"{ref} IS NOT NULL", f"{ref} NOT IN ({source_list(value_map, source_type, platform)})"]
        checks += ["", f"-- {number}. Source values for {name} that its value mapping doesn't list. This should return "
                       "no rows" + (", or only values meant to fall to the default." if value_map["default_kind"] != "null"
                                     else "."),
                   _end(f"SELECT {ref} AS source_value, COUNT(*) AS row_count\n{from_part}\nWHERE "
                        + "\n  AND ".join(where) + f"\nGROUP BY {ref}\nORDER BY row_count DESC\nLIMIT 50")]
        number += 1
    field_rules = {c.name: (quality or {}).get((target.id, c.name)) for c in target.columns}
    counts_sql = [expr for c in target.columns if field_rules[c.name]
                  for expr in check_columns(c.name, q(c.name), field_rules[c.name], c.data_type, platform)]
    if counts_sql:
        checks += ["", f"-- {number}. Data quality rules. Every count should be 0.",
                   f"WITH load AS (\n{load}\n)\nSELECT\n    " + ",\n    ".join(counts_sql) + "\nFROM load;"]
        number += 1
    target_lang = "Databricks" if target.platform == "DATABRICKS" else "Snowflake"
    checks += ["", f"-- After the load, in {target_lang}: this should match load_rows.",
               f"SELECT COUNT(*) AS target_rows FROM {target.name};"]
    return "\n".join(header) + "\n" + _end(query) + "\n" + "\n".join(checks) + "\n"
