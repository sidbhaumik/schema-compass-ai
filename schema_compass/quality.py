"""Field-level data quality rules: the acceptance criteria for a target field.

A field can be required, unique, limited to a list of allowed values, made to match a pattern, kept
within a range, or given a maximum length. Draft SQL turns the rules into one check query that counts
the rows breaking each rule in the load's output, so every count should be 0.
"""
from __future__ import annotations

import re
from datetime import date, datetime

from .text import type_family
from .value_maps import literal, quote_text

MAX_ALLOWED = 500
MAX_VALUE = 200
MAX_PATTERN = 300
MAX_NOTE = 500
NUMBER = re.compile(r"-?\d+(\.\d+)?")
RANGED = ("INTEGER", "DECIMAL", "DATE", "TIMESTAMP", "TEXT")


def _text(value, limit: int, what: str) -> str:
    text = "" if value is None else str(value).strip()
    if len(text) > limit:
        raise ValueError(f"{what} is limited to {limit} characters.")
    return text


def _bound(value: str, family: str | None, which: str):
    """Check a minimum or maximum against the field's type. Returns a value that sorts correctly."""
    if family in ("INTEGER", "DECIMAL"):
        if not NUMBER.fullmatch(value):
            raise ValueError(f"The {which} must be a number for {'an integer' if family == 'INTEGER' else 'a decimal'} field.")
        return float(value)
    if family == "DATE":
        try:
            return date.fromisoformat(value)
        except ValueError:
            raise ValueError(f"The {which} must be a date written as YYYY-MM-DD.") from None
    if family == "TIMESTAMP":
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            raise ValueError(f"The {which} must be written as YYYY-MM-DD or YYYY-MM-DD HH:MM:SS.") from None
    if family in RANGED or family is None:
        return value
    raise ValueError(f"A range doesn't apply to a {family.lower()} field.")


def normalize(body: dict, data_type: str | None) -> dict:
    """Check a field's rules. Raises ValueError naming the problem. Returns {} when no rule is set."""
    family = type_family(data_type)
    allowed, seen = [], set()
    for item in body.get("allowed") or []:
        value = _text(item, MAX_VALUE, "An allowed value")
        if value and value not in seen:
            seen.add(value)
            allowed.append(value)
    if len(allowed) > MAX_ALLOWED:
        raise ValueError(f"At most {MAX_ALLOWED} allowed values.")
    pattern = _text(body.get("pattern"), MAX_PATTERN, "The pattern")
    if pattern:
        try:
            re.compile(pattern)
        except re.error as error:
            raise ValueError(f"The pattern isn't a valid regular expression: {error}.") from None
    low, high = _text(body.get("min"), MAX_VALUE, "The minimum"), _text(body.get("max"), MAX_VALUE, "The maximum")
    if low and high and _bound(low, family, "minimum") > _bound(high, family, "maximum"):
        raise ValueError("The minimum is greater than the maximum.")
    for value, which in ((low, "minimum"), (high, "maximum")):
        if value:
            _bound(value, family, which)
    length = body.get("max_length")
    if length in ("", None):
        length = None
    else:
        try:
            length = int(length)
        except (TypeError, ValueError):
            raise ValueError("The maximum length must be a whole number.") from None
        if not 1 <= length <= 1_000_000:
            raise ValueError("The maximum length must be between 1 and 1,000,000.")
    rules = dict(required=bool(body.get("required")), unique=bool(body.get("unique")), allowed=allowed,
                 pattern=pattern, min=low, max=high, max_length=length,
                 note=_text(body.get("note"), MAX_NOTE, "The note"))
    if not any(v for k, v in rules.items() if k != "note"):
        if rules["note"]:
            raise ValueError("Set at least one rule; a note alone isn't a rule.")
        return {}
    return rules


def summary(rules: dict | None) -> str:
    """A short description: "required, unique, 3 allowed values"."""
    if not rules:
        return ""
    parts = [k for k in ("required", "unique") if rules.get(k)]
    if rules.get("allowed"):
        n = len(rules["allowed"])
        parts.append(f"{n} allowed value{'s' if n != 1 else ''}")
    if rules.get("pattern"):
        parts.append("pattern")
    if rules.get("min") and rules.get("max"):
        parts.append(f"{rules['min']} to {rules['max']}")
    elif rules.get("min"):
        parts.append(f"at least {rules['min']}")
    elif rules.get("max"):
        parts.append(f"at most {rules['max']}")
    if rules.get("max_length"):
        parts.append(f"up to {rules['max_length']} characters")
    return ", ".join(parts)


def describe(rules: dict | None) -> str:
    """Every rule spelled out, for sheets: allowed values and the pattern in full."""
    if not rules:
        return ""
    parts = [k for k in ("required", "unique") if rules.get(k)]
    if rules.get("allowed"):
        parts.append("one of " + ", ".join(rules["allowed"]))
    if rules.get("pattern"):
        parts.append(f"matches {rules['pattern']}")
    if rules.get("min"):
        parts.append(f"at least {rules['min']}")
    if rules.get("max"):
        parts.append(f"at most {rules['max']}")
    if rules.get("max_length"):
        parts.append(f"up to {rules['max_length']} characters")
    return "; ".join(parts)


def _bound_literal(value: str, data_type: str | None, platform: str = "SNOWFLAKE") -> str:
    family = type_family(data_type)
    if family == "DATE":
        return f"DATE {quote_text(value, platform)}"
    if family == "TIMESTAMP":
        return f"TIMESTAMP {quote_text(value, platform)}"
    return literal(value, data_type, platform)


def _quote(text: str, platform: str) -> str:
    return quote_text(text, platform)


CHECK_NAMES = {
    "missing": "Required, but empty",
    "duplicates": "Unique, but repeated",
    "not_allowed": "Not an allowed value",
    "bad_pattern": "Doesn't match the pattern",
    "below_min": "Below the minimum",
    "above_max": "Above the maximum",
    "too_long": "Longer than the maximum length",
}


def check_columns(name: str, ref: str, rules: dict, data_type: str | None, platform: str) -> list[str]:
    """Aggregate expressions, one per rule, that count the rows breaking it. Each is named after the field."""
    label = re.sub(r"[^A-Za-z0-9_]+", "_", name).strip("_").lower() or "field"
    return [f"{expr} AS {label}_{what}" for what, expr in check_exprs(ref, rules, data_type, platform)]


def check_exprs(ref: str, rules: dict, data_type: str | None, platform: str) -> list[tuple[str, str]]:
    """(rule, aggregate expression) pairs: each expression counts the rows breaking that rule."""
    family = type_family(data_type)
    text_type = "STRING" if platform == "DATABRICKS" else "VARCHAR"
    as_text = ref if family in ("TEXT", None) else f"CAST({ref} AS {text_type})"
    out = []

    def count(condition: str, what: str):
        out.append((what, f"SUM(CASE WHEN {condition} THEN 1 ELSE 0 END)"))

    if rules.get("required"):
        count(f"{ref} IS NULL OR TRIM({ref}) = ''" if family == "TEXT" else f"{ref} IS NULL", "missing")
    if rules.get("unique"):
        out.append(("duplicates", f"COUNT({ref}) - COUNT(DISTINCT {ref})"))
    if rules.get("allowed"):
        values = ", ".join(literal(v, data_type, platform) for v in rules["allowed"])
        count(f"{ref} IS NOT NULL AND {ref} NOT IN ({values})", "not_allowed")
    if rules.get("pattern"):
        if platform == "DATABRICKS":
            matches = f"{as_text} RLIKE {_quote('^(' + rules['pattern'] + ')$', platform)}"
        else:  # Snowflake's REGEXP_LIKE matches the whole value
            matches = f"REGEXP_LIKE({as_text}, {_quote(rules['pattern'], platform)})"
        count(f"{ref} IS NOT NULL AND NOT {matches}", "bad_pattern")
    if rules.get("min"):
        count(f"{ref} < {_bound_literal(rules['min'], data_type, platform)}", "below_min")
    if rules.get("max"):
        count(f"{ref} > {_bound_literal(rules['max'], data_type, platform)}", "above_max")
    if rules.get("max_length"):
        count(f"LENGTH({as_text}) > {rules['max_length']}", "too_long")
    return out


def suggestions(profile: dict | None, value_map: dict | None, data_type: str | None) -> list[dict]:
    """Rules a source profile or value mapping points to, each with the reason, for the editor to offer."""
    out, profile = [], profile or {}
    if profile.get("null_pct") == 0:
        out.append(dict(rule="required", value=True, reason="the source column has no nulls in its profile"))
    rows, distinct = profile.get("row_count"), profile.get("distinct_count")
    if rows and distinct and rows == distinct and rows > 1:
        out.append(dict(rule="unique", value=True, reason=f"every one of {rows:,} source rows has its own value"))
    if value_map and value_map.get("entries") and value_map.get("default_kind") != "keep":
        targets = list(dict.fromkeys(e["target"] for e in value_map["entries"]))
        if value_map.get("default_kind") == "value":
            targets = list(dict.fromkeys(targets + [value_map["default_value"]]))
        out.append(dict(rule="allowed", value=targets, reason="the target values of the field's value mapping"))
    elif not value_map:
        family = type_family(data_type)
        for key, rule in (("min_value", "min"), ("max_value", "max")):
            value = profile.get(key)
            if value and family in ("INTEGER", "DECIMAL", "DATE", "TIMESTAMP"):
                try:
                    _bound(str(value), family, rule)
                except ValueError:
                    continue
                out.append(dict(rule=rule, value=str(value), reason=f"the source profile's {rule}imum"))
    return out
