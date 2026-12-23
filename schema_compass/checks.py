"""Data checks: run a target table's data quality rules against the loaded table and keep the counts.

Each check is one aggregate query the app writes from the saved rules (never from text someone typed as SQL),
so it returns a single row of counts: how many rows the table has and how many break each rule. No data rows
leave the warehouse. Checks run on Databricks SQL warehouses and are off until an admin names a warehouse.

On Databricks Apps with user authorization, a check runs as the person who asked for it, so it can only read
tables they can read. Elsewhere it uses the server's own Databricks credentials.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import time
from dataclasses import dataclass

from .catalog import Table
from .quality import CHECK_NAMES, check_exprs
from .table_rules import quoter

DEFAULT_TIMEOUT = 120
MAX_TIMEOUT = 600
log = logging.getLogger(__name__)
_PART = re.compile(r"[^`\x00-\x1f]{1,255}")


@dataclass
class CheckConfig:
    warehouse_id: str | None = None
    auth: str = "user"          # user: run as the signed-in person when the proxy passes their token; app: server
    timeout: int = DEFAULT_TIMEOUT

    @property
    def enabled(self) -> bool:
        return bool(self.warehouse_id)

    @classmethod
    def from_env(cls, env=None) -> "CheckConfig":
        env = os.environ if env is None else env
        auth = (env.get("SCHEMA_COMPASS_CHECK_AUTH") or "user").strip().lower()
        if auth not in ("user", "app"):
            raise ValueError("SCHEMA_COMPASS_CHECK_AUTH must be user or app.")
        try:
            timeout = int(env.get("SCHEMA_COMPASS_CHECK_TIMEOUT") or DEFAULT_TIMEOUT)
        except ValueError:
            raise ValueError("SCHEMA_COMPASS_CHECK_TIMEOUT must be a number of seconds.")
        return cls(warehouse_id=(env.get("SCHEMA_COMPASS_CHECK_WAREHOUSE") or "").strip() or None, auth=auth,
                   timeout=max(10, min(timeout, MAX_TIMEOUT)))


def table_name(name: str) -> str | None:
    """A Unity Catalog table name with each part quoted, or None for a name that can't be one."""
    parts = name.split(".")
    if not 1 <= len(parts) <= 3 or not all(_PART.fullmatch(p) and p.strip() == p for p in parts):
        return None
    return ".".join(f"`{p}`" for p in parts)


def build(target: Table, quality: dict, key_columns: list[str] | None = None) -> tuple[dict | None, str | None]:
    """(plan, None) with the check query and what each of its result columns means, or (None, reason) when
    the table can't be checked. quality maps (table id, column) to rules; key_columns come from the table rules."""
    if target.platform != "DATABRICKS":
        return None, (f"Checks run on Databricks tables; {target.name} is on {target.platform.title()}. "
                      "Use Draft SQL or the dbt export to check it.")
    name = table_name(target.name)
    if name is None:
        return None, f"{target.name} isn't a table name a check can read."
    q = quoter("DATABRICKS")
    items, exprs = [], ["COUNT(*) AS row_count"]
    for column in target.columns:
        rules = quality.get((target.id, column.name)) or {}
        for what, expr in check_exprs(q(column.name), rules, column.data_type, "DATABRICKS"):
            alias = f"c{len(items)}"
            exprs.append(f"{expr} AS {alias}")
            items.append(dict(alias=alias, column=column.name, rule=what, label=CHECK_NAMES[what]))
    keys = [k for k in key_columns or [] if target.column(k)]
    if keys:
        alias = f"c{len(items)}"
        distinct = ", ".join(q(target.column(k).name) for k in keys)
        exprs.append(f"COUNT(*) - COUNT(DISTINCT {distinct}) AS {alias}")
        items.append(dict(alias=alias, column=None, rule="key_duplicates",
                          label=f"Key ({', '.join(keys)}) repeated or empty", key=keys))
    if not items:
        return None, f"{target.name} has no data quality rules or key to check yet. Add rules to its fields first."
    sql = "SELECT\n    " + ",\n    ".join(exprs) + f"\nFROM {name}"
    return dict(sql=sql, items=items, fingerprint=hashlib.sha256(sql.encode()).hexdigest()[:16]), None


def _count(value) -> int:
    try:
        return int(float(value)) if value is not None else 0
    except (TypeError, ValueError):
        return 0


def interpret(plan: dict, row: dict) -> dict:
    """The stored result of a run: the row count and, per rule, how many rows break it."""
    results = [dict(item, failing=_count(row.get(item["alias"]))) for item in plan["items"]]
    for r in results:
        r.pop("alias", None)
    failing = [r for r in results if r["failing"]]
    return dict(rows=_count(row.get("row_count")), results=results, failed=len(failing), passed=not failing,
                fingerprint=plan["fingerprint"], sql=plan["sql"])


class CheckError(RuntimeError):
    """A check that couldn't run, with a message for the person who started it."""


def _reason(error: Exception, what: str = "check") -> str:
    """What to tell the person when Databricks refused the request, without the SDK's own text."""
    from databricks.sdk.errors import NotFound, PermissionDenied, Unauthenticated
    if isinstance(error, PermissionDenied):
        return f"Databricks refused the {what}: it needs Can use on the SQL warehouse, and the sql scope on the app."
    if isinstance(error, Unauthenticated):
        return "Databricks didn't accept the sign-in. Reload the page and try again."
    if isinstance(error, NotFound):
        return "The SQL warehouse wasn't found. Ask an administrator to check its ID."
    return f"The {what} couldn't reach the SQL warehouse. The server log has the details."


class DatabricksRunner:
    """Runs the app's queries on a SQL warehouse with the Statement Execution API."""

    def __init__(self, config: CheckConfig):
        self.config = config

    def client(self, token: str | None):
        from databricks.sdk import WorkspaceClient
        if token:  # the signed-in person's token, from Databricks Apps user authorization
            host = os.environ.get("DATABRICKS_HOST")
            if not host:
                raise CheckError("DATABRICKS_HOST isn't set, so this can't run as you.")
            return WorkspaceClient(host=host, token=token, auth_type="pat")
        return WorkspaceClient()

    def run(self, sql: str, token: str | None = None) -> dict:
        """The one row a check query returns."""
        rows = self.query(sql, token, max_rows=1)
        return rows[0] if rows else {}

    def query(self, sql: str, token: str | None = None, max_rows: int = 10_000, what: str = "check") -> list[dict]:
        """Every row, or a CheckError if there are more than max_rows (or more than Databricks returns inline)."""
        from databricks.sdk.service.sql import ExecuteStatementRequestOnWaitTimeout, StatementState
        try:
            client = self.client(token)
            response = client.statement_execution.execute_statement(
                statement=sql, warehouse_id=self.config.warehouse_id, wait_timeout="30s",
                on_wait_timeout=ExecuteStatementRequestOnWaitTimeout.CONTINUE, row_limit=max_rows)
            deadline = time.monotonic() + self.config.timeout
            pending = (StatementState.PENDING, StatementState.RUNNING)
            while response.status and response.status.state in pending:
                if time.monotonic() > deadline:
                    client.statement_execution.cancel_execution(response.statement_id)
                    raise CheckError(f"The {what} took longer than {self.config.timeout} seconds and was cancelled.")
                time.sleep(2)
                response = client.statement_execution.get_statement(response.statement_id)
            result, values = response.result, []
            while result is not None and response.status and response.status.state == StatementState.SUCCEEDED:
                values += result.data_array or []
                if result.next_chunk_index is None:
                    break
                result = client.statement_execution.get_statement_result_chunk_n(
                    response.statement_id, result.next_chunk_index)
        except CheckError:
            raise
        except Exception as error:  # SDK messages can name the host and profile, so they go to the server log
            log.warning("Data %s request failed: %s: %s", what, type(error).__name__, error)
            raise CheckError(_reason(error, what)) from None
        state = response.status.state if response.status else None
        if state != StatementState.SUCCEEDED:
            message = response.status.error.message if response.status and response.status.error else state
            raise CheckError(f"The {what} failed in the warehouse: {message}")
        if response.manifest.truncated:
            raise CheckError("That's more than one request can return. Choose fewer schemas.")
        names = [c.name for c in response.manifest.schema.columns]
        return [dict(zip(names, row)) for row in values]
