"""Importing metadata from Unity Catalog: the queries, what is kept, and who may do it."""
import csv
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

from fastapi.testclient import TestClient

from schema_compass import unity
from schema_compass.api import create_app
from schema_compass.checks import CheckConfig, CheckError, DatabricksRunner
from schema_compass.security import AuthConfig, RateLimiter
from schema_compass.workspace import Workspace
from tests.test_notify import SLACK, FakeNotifier

ROOT = Path(__file__).resolve().parents[1]
CSRF = {"X-Schema-Compass": "1"}


def row(table, column, data_type="STRING", comment=None, table_comment=None):
    return dict(PLATFORM="DATABRICKS", TABLE_PHYSICAL_NAME=table, TABLE_LOGICAL_NAME=None, TABLE_DESCRIPTION=table_comment,
                COLUMN_PHYSICAL_NAME=column, COLUMN_LOGICAL_NAME=None, COLUMN_DESCRIPTION=comment,
                COLUMN_DATATYPE=data_type, COLUMN_LENGTH=None)


class FakeWarehouse:
    def __init__(self, rows=(), error=None, bare=()):
        self.rows, self.error, self.bare, self.calls = list(rows), error, list(bare), []  # bare: tables without columns

    def query(self, sql, token=None, max_rows=10_000, what="check"):
        self.calls.append((sql, token))
        if self.error:
            raise CheckError(self.error)
        if sql == "SHOW CATALOGS":
            return [dict(catalog=c) for c in ("system", "main", "Crm", "hive_metastore")]
        if "GROUP BY" in sql:
            return [dict(name="sales", tables="2")]
        chosen = lambda t: f"`{t.split('.')[0]}`" in sql and f"'{t.split('.')[1]}'" in sql
        if "information_schema.columns" not in sql:
            names = {r["TABLE_PHYSICAL_NAME"] for r in self.rows} | set(self.bare)
            return [dict(name=t) for t in names if chosen(t)]
        return [r for r in self.rows if chosen(r["TABLE_PHYSICAL_NAME"])]


class RunnerTests(unittest.TestCase):
    def runner(self, truncated=False):
        from databricks.sdk.service.sql import StatementState

        api = mock.Mock()
        api.execute_statement.return_value = NS(
            statement_id="s1", status=NS(state=StatementState.SUCCEEDED, error=None),
            manifest=NS(truncated=truncated, schema=NS(columns=[NS(name="a"), NS(name="b")])),
            result=NS(data_array=[["1", "2"]], next_chunk_index=1))
        api.get_statement_result_chunk_n.return_value = NS(data_array=[["3", None]], next_chunk_index=None)
        runner = DatabricksRunner(CheckConfig(warehouse_id="wh1"))
        runner.client = mock.Mock(return_value=NS(statement_execution=api))
        return runner, api

    def test_reads_every_chunk(self):
        runner, api = self.runner()
        self.assertEqual(runner.query("SELECT 1", max_rows=50), [dict(a="1", b="2"), dict(a="3", b=None)])
        self.assertEqual(api.execute_statement.call_args.kwargs["row_limit"], 50)

    def test_partial_results_are_refused(self):
        with self.assertRaisesRegex(CheckError, "fewer schemas"):
            self.runner(truncated=True)[0].query("SELECT 1")


class UnitTests(unittest.TestCase):
    def test_names_are_quoted_or_refused(self):
        warehouse = FakeWarehouse([row("my-cat.it's.t", "a")])
        with self.assertRaises(CheckError):  # the fake doesn't match the escaped name, so nothing is found
            unity.fetch(warehouse, None, {"my-cat": ["it's"]}, 100)
        self.assertIn("FROM `my-cat`.information_schema.columns", warehouse.calls[0][0])
        self.assertIn("IN ('it\\'s')", warehouse.calls[0][0])
        for bad in ("a`b", "", " a", "a\nb"):
            with self.assertRaises(ValueError):
                unity.list_schemas(warehouse, None, bad)
        self.assertEqual(len(warehouse.calls), 2)

    def test_too_many_columns(self):
        with self.assertRaisesRegex(CheckError, "fewer schemas"):
            unity.fetch(FakeWarehouse([row("main.s.t", c) for c in "abc"]), None, {"main": ["s"]}, 2)

    def test_merge_keeps_what_unity_catalog_lacks(self):
        old = [dict(row("main.s.t", "a", comment="old"), COLUMN_LOGICAL_NAME="Alpha", TABLE_LOGICAL_NAME="Tee"),
               dict(row("main.s.t", "b", comment="kept"), COLUMN_LOGICAL_NAME="Beta"), row("main.other.t", "z"),
               dict(row("DB.S.T", "x"), PLATFORM="SNOWFLAKE")]
        new = [row("main.s.t", "a", comment="new"), row("main.s.t", "B"), row("main.s.t", "c")]
        out = unity.merge(new, old, {"main": ["s"]}, False)
        self.assertEqual([(r["COLUMN_LOGICAL_NAME"], r["COLUMN_DESCRIPTION"]) for r in out],
                         [("Alpha", "new"), ("Beta", "kept"), (None, None)])
        self.assertEqual({r["TABLE_LOGICAL_NAME"] for r in out[:1]}, {"Tee"})
        kept = unity.merge(new, old, {"main": ["s"]}, True)
        self.assertEqual([r["TABLE_PHYSICAL_NAME"] for r in kept], ["main.other.t", "DB.S.T"] + ["main.s.t"] * 3)


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Workspace(self.tmp.name)
        self.project = self.ws.seed_demo(ROOT / "samples")
        self.base = f"/api/projects/{self.project.id}"
        self.rows = [row("main.sales.orders", "order_id", "BIGINT", "Order key", "Orders"),
                     row("main.sales.orders", "status"), row("Crm.core.people", "id")]

    def tearDown(self):
        self.tmp.cleanup()

    def app(self, warehouse=None, auth=None, enabled=True, notifier=None, check_auth="user"):
        checks = CheckConfig(warehouse_id="wh1" if enabled else None, auth=check_auth)
        return TestClient(create_app(self.ws, auth=auth, checks=checks, check_runner=warehouse or FakeWarehouse(self.rows),
                                     notifier=notifier or FakeNotifier(), limiter=RateLimiter()), headers=CSRF)

    def load(self, client, side="target", headers=None, **body):
        return client.post(f"{self.base}/unity/{side}", json=body, headers=headers or {})

    def tables(self):
        with open(self.project.path("target"), newline="", encoding="utf-8") as handle:
            return {r["TABLE_PHYSICAL_NAME"] for r in csv.DictReader(handle)}

    def test_off_without_a_warehouse(self):
        client = self.app(enabled=False)
        self.assertFalse(client.get("/api/config").json()["unity_import"])
        for r in (client.get(f"{self.base}/unity/catalogs"), self.load(client, catalog="main", schemas=["sales"])):
            self.assertEqual(r.status_code, 409)
            self.assertIn("SCHEMA_COMPASS_CHECK_WAREHOUSE", r.json()["detail"])

    def test_browse(self):
        client = self.app()
        self.assertTrue(client.get("/api/config").json()["unity_import"])
        self.assertEqual(client.get(f"{self.base}/unity/catalogs").json()["catalogs"], ["Crm", "main"])
        r = client.get(f"{self.base}/unity/schemas", params=dict(catalog="main")).json()
        self.assertEqual(r["schemas"], [dict(name="sales", tables=2)])
        self.assertEqual(client.get(f"{self.base}/unity/schemas", params=dict(catalog="a`b")).status_code, 400)

    def test_removing_tables_needs_confirmation(self):
        client, before = self.app(), self.tables()
        r = self.load(client, catalog="main", schemas=["sales"]).json()
        self.assertTrue(r["needs_confirmation"])
        self.assertEqual((r["changes"]["removed"], len(r["changes"]["removed_tables"])), (len(before), min(10, len(before))))
        self.assertEqual(self.tables(), before)
        r = self.load(client, catalog="main", schemas=["sales"], confirm=True).json()
        self.assertEqual((r["tables"], r["columns"], r["file"]), (1, 2, "Unity Catalog: main.sales"))
        self.assertEqual(self.tables(), {"main.sales.orders"})
        self.assertIn("metadata_imported", [a["action"] for a in client.get(f"{self.base}/audit").json()])

    def test_keep_others_then_refresh(self):
        warehouse, notifier = FakeWarehouse(self.rows), FakeNotifier()
        client, before = self.app(warehouse, notifier=notifier), self.tables()
        client.put(f"{self.base}/notifications", json=dict(webhook=SLACK))
        self.assertEqual(self.load(client, refresh=True).status_code, 409)
        for catalog, schema in (("main", "sales"), ("Crm", "core")):
            r = self.load(client, catalog=catalog, schemas=[schema], keep_others=True)
            self.assertEqual(r.json()["changes"]["added_tables"], 1, r.text)
        self.assertEqual(self.tables(), before | {"main.sales.orders", "Crm.core.people"})
        self.assertEqual(client.get(self.base).json()["target_unity"], {"main": ["sales"], "Crm": ["core"]})

        saved = client.post(f"{self.base}/feedback", json=dict(
            target_table="main.sales.orders", target_column="status", decision="approved", reviewer="Ana",
            source_table="SRC_DW.SALES.ORD_HDR", source_column="ORD_NBR"))
        self.assertEqual(saved.status_code, 200, saved.text)
        warehouse.rows = [row("main.sales.orders", "order_id", "STRING"), row("main.sales.orders", "total"), self.rows[2]]
        r = self.load(client, refresh=True).json()
        self.assertEqual({k: r["changes"][k] for k in ("removed", "added_columns", "removed_columns", "retyped_columns")},
                         dict(removed=0, added_columns=1, removed_columns=1, retyped_columns=1))
        self.assertEqual(r["stale_decisions"], 1)
        self.assertIn("1 decision to recheck", notifier.posts[-1][1]["text"])
        self.assertEqual(self.tables(), before | {"main.sales.orders", "Crm.core.people"})

    def test_lower_case_types_do_not_flag_decisions(self):
        table = "lumen.sales.returns"
        with open(self.project.path("target"), newline="", encoding="utf-8") as handle:
            rows = [dict(row(table, r["COLUMN_PHYSICAL_NAME"], r["COLUMN_DATATYPE"].lower())) for r in csv.DictReader(handle)
                    if r["TABLE_PHYSICAL_NAME"] == table]
        warehouse = FakeWarehouse(rows)
        client = self.app(warehouse)
        for target, source in (("refund_amount", "RFND_AMT"), ("return_id", "RTN_ID")):
            saved = client.post(f"{self.base}/feedback", json=dict(target_table=table, target_column=target, decision="approved",
                                reviewer="Ana", source_table="SRC_DW.SALES.RTN_TXN", source_column=source))
            self.assertEqual(saved.status_code, 200, saved.text)
        r = self.load(client, catalog="lumen", schemas=["sales"], keep_others=True, confirm=True).json()
        self.assertEqual((r["changes"]["retyped_columns"], r["stale_decisions"]), (0, 0))
        next(x for x in rows if x["COLUMN_PHYSICAL_NAME"] == "refund_amount")["COLUMN_DATATYPE"] = "decimal(14,2)"
        warehouse.rows = rows
        r = self.load(client, refresh=True).json()
        self.assertEqual((r["changes"]["retyped_columns"], r["stale_decisions"]), (1, 1))

    def test_an_uploaded_file_ends_refreshing(self):
        client = self.app()
        self.load(client, catalog="main", schemas=["sales"], confirm=True)
        client.post(f"{self.base}/metadata/target", files=dict(file=("t.csv", "table_name,column_name\na.b.c,d\n")))
        self.assertNotIn("target_unity", client.get(self.base).json())

    def test_nothing_found_or_an_error_changes_nothing(self):
        before = self.tables()
        r = self.load(self.app(FakeWarehouse()), catalog="main", schemas=["sales"], confirm=True)
        self.assertEqual(r.status_code, 502)
        self.assertIn("Nothing was changed", r.json()["detail"])
        self.assertEqual(self.load(self.app(FakeWarehouse(error="no")), catalog="main", schemas=["sales"]).status_code, 502)
        self.assertEqual(self.load(self.app(), catalog="main", schemas=[]).status_code, 400)
        self.assertEqual(self.tables(), before)

    def test_tables_without_columns_are_reported(self):
        r = self.load(self.app(FakeWarehouse(self.rows, bare=["main.sales.b", "main.sales.a"])), catalog="main",
                      schemas=["sales"], confirm=True).json()
        self.assertEqual((r["tables"], r["skipped"], r["skipped_tables"]), (1, 2, ["main.sales.a", "main.sales.b"]))
        r = self.load(self.app(FakeWarehouse(bare=["main.sales.a"])), catalog="main", schemas=["sales"], confirm=True)
        self.assertEqual(r.status_code, 502)
        self.assertIn("no columns for the 1 table in", r.json()["detail"])

    def test_owners_only_and_as_themselves(self):
        auth = AuthConfig(mode="proxy", admins={"ana@example.com"})
        warehouse = FakeWarehouse(self.rows)
        client = self.app(warehouse, auth=auth)
        ana, mei = {"X-Forwarded-Email": "ana@example.com"}, {"X-Forwarded-Email": "mei@example.com"}
        client.post(f"{self.base}/members", json=dict(email="mei@example.com", role="reviewer"), headers=ana)
        token = {"X-Forwarded-Access-Token": "user-token"}
        for path in ("catalogs", "schemas?catalog=main"):
            self.assertEqual(client.get(f"{self.base}/unity/{path}", headers=dict(mei, **token)).status_code, 403)
        self.assertEqual(self.load(client, headers=dict(mei, **token), catalog="main", schemas=["sales"]).status_code, 403)
        missing = client.get(f"{self.base}/unity/catalogs", headers=ana)
        self.assertEqual(missing.status_code, 409)
        self.assertIn("user authorization", missing.json()["detail"])
        self.assertEqual(warehouse.calls, [])
        r = self.load(client, headers=dict(ana, **token), catalog="main", schemas=["sales"], confirm=True)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(warehouse.calls[-1][1], "user-token")
        self.assertNotIn("user-token", str(client.get(f"{self.base}/audit", headers=ana).json()))


if __name__ == "__main__":
    unittest.main()
