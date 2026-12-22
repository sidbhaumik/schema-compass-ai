"""Data checks: the query written from a table's rules, reading its counts, and running it through the API."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from schema_compass.api import create_app
from schema_compass.catalog import Column, Table
from schema_compass.checks import CheckConfig, CheckError, DatabricksRunner, build, interpret, table_name
from schema_compass.security import AuthConfig, RateLimiter
from schema_compass.workspace import Workspace
from tests.test_notify import SLACK, FakeNotifier

ROOT = Path(__file__).resolve().parents[1]
CSRF = {"X-Schema-Compass": "1"}
ORDERS = "lumen.sales.orders"


def table(platform="DATABRICKS", name="main.sales.orders"):
    return Table(name=name, platform=platform, columns=[Column(name="order_id", data_type="BIGINT"),
                                                        Column(name="order status", data_type="STRING"),
                                                        Column(name="total", data_type="DECIMAL(12,2)")])


class FakeRunner:
    """Answers every check with fixed counts and records what it was asked to run."""

    def __init__(self, row=None, error=None):
        self.row, self.error, self.calls = row or {}, error, []

    def run(self, sql, token=None):
        self.calls.append((sql, token))
        if self.error:
            raise CheckError(self.error)
        return self.row


class UnitTests(unittest.TestCase):
    def test_query_counts_each_rule_and_the_key(self):
        t = table()
        quality = {(t.id, "order_id"): dict(required=True, unique=True),
                   (t.id, "order status"): dict(allowed=["OPEN", "it's done"], max_length=20),
                   (t.id, "total"): dict(min="0", author="ana", versions=2)}
        plan, _ = build(t, quality, key_columns=["order_id", "gone"])
        sql = plan["sql"]
        self.assertTrue(sql.startswith("SELECT\n    COUNT(*) AS row_count,"))
        self.assertIn("FROM `main`.`sales`.`orders`", sql)
        self.assertIn("SUM(CASE WHEN order_id IS NULL THEN 1 ELSE 0 END) AS c0", sql)
        self.assertIn("COUNT(order_id) - COUNT(DISTINCT order_id) AS c1", sql)
        self.assertIn("`order status` NOT IN ('OPEN', 'it\\'s done')", sql)  # Databricks escapes with a backslash
        self.assertIn("COUNT(*) - COUNT(DISTINCT order_id) AS c5", sql)
        self.assertEqual([(i["column"], i["rule"]) for i in plan["items"]],
                         [("order_id", "missing"), ("order_id", "duplicates"), ("order status", "not_allowed"),
                          ("order status", "too_long"), ("total", "below_min"), (None, "key_duplicates")])
        self.assertEqual(plan["items"][-1]["key"], ["order_id"])
        self.assertEqual(build(t, quality, ["order_id", "gone"])[0]["fingerprint"], plan["fingerprint"])
        self.assertNotEqual(build(t, quality)[0]["fingerprint"], plan["fingerprint"])

    def test_only_databricks_tables_with_rules(self):
        for t, reason in [(table("SNOWFLAKE", "DB.SALES.ORDERS"), "Databricks"), (table(), "no data quality rules"),
                          (table(name="a.b.c.d"), "isn't a table name")]:
            plan, why = build(t, {})
            self.assertIsNone(plan)
            self.assertIn(reason, why)

    def test_table_names_are_quoted_or_refused(self):
        self.assertEqual(table_name("cat.my-schema.t 1"), "`cat`.`my-schema`.`t 1`")
        for bad in ("a.b.c.d", "a..b", "t`; DROP TABLE x; --", "a.b\n.c", " a.b", ""):
            self.assertIsNone(table_name(bad), bad)

    def test_interpret(self):
        t = table()
        plan, _ = build(t, {(t.id, "order_id"): dict(required=True, unique=True)})
        result = interpret(plan, {"row_count": "1200", "c0": "3", "c1": None})
        self.assertEqual((result["rows"], result["failed"], result["passed"]), (1200, 1, False))
        self.assertEqual([(r["rule"], r["failing"]) for r in result["results"]], [("missing", 3), ("duplicates", 0)])
        self.assertNotIn("alias", result["results"][0])
        self.assertTrue(interpret(plan, {"row_count": "0", "c0": "0", "c1": "0"})["passed"])

    def test_connection_errors_dont_show_the_sdk_text(self):
        from databricks.sdk.errors import PermissionDenied

        for error, message in [(ValueError("auth failed. Config: host=https://secret-host, profile=me"), "couldn't reach"),
                               (PermissionDenied("no access to secret-host"), "Can use on the SQL warehouse")]:
            runner = DatabricksRunner(CheckConfig(warehouse_id="wh1"))
            runner.client = mock.Mock(side_effect=error)
            with self.assertLogs("schema_compass.checks", "WARNING"), self.assertRaises(CheckError) as caught:
                runner.run("SELECT 1")
            self.assertIn(message, str(caught.exception))
            self.assertNotIn("secret-host", str(caught.exception))

    def test_config(self):
        self.assertFalse(CheckConfig.from_env({}).enabled)
        c = CheckConfig.from_env({"SCHEMA_COMPASS_CHECK_WAREHOUSE": " abc123 ", "SCHEMA_COMPASS_CHECK_AUTH": "APP",
                                  "SCHEMA_COMPASS_CHECK_TIMEOUT": "5000"})
        self.assertEqual((c.enabled, c.warehouse_id, c.auth, c.timeout), (True, "abc123", "app", 600))
        for env in ({"SCHEMA_COMPASS_CHECK_AUTH": "root"}, {"SCHEMA_COMPASS_CHECK_TIMEOUT": "soon"}):
            with self.assertRaises(ValueError):
                CheckConfig.from_env(env)


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Workspace(self.tmp.name)
        self.project = self.ws.seed_demo(ROOT / "samples")
        self.base = f"/api/projects/{self.project.id}"

    def tearDown(self):
        self.tmp.cleanup()

    def app(self, runner=None, auth=None, enabled=True, notifier=None, check_auth="user"):
        checks = CheckConfig(warehouse_id="wh1" if enabled else None, auth=check_auth)
        return TestClient(create_app(self.ws, auth=auth, checks=checks, check_runner=runner,
                                     notifier=notifier or FakeNotifier(), limiter=RateLimiter()), headers=CSRF)

    def rules(self, client, column="order_id", **rules):
        r = client.put(f"{self.base}/quality-rules", json=dict(target_table=ORDERS, target_column=column,
                                                                author="Ana", **rules))
        self.assertEqual(r.status_code, 200, r.text)

    def run_checks(self, client, **headers):
        return client.post(f"{self.base}/checks", json=dict(target_table=ORDERS), headers=headers)

    def test_off_by_default(self):
        client = self.app(enabled=False)
        self.assertFalse(client.get("/api/config").json()["data_checks"])
        self.rules(client, required=True)
        view = client.get(f"{self.base}/checks", params=dict(table=ORDERS)).json()
        self.assertFalse(view["can_run"])
        self.assertIn("SCHEMA_COMPASS_CHECK_WAREHOUSE", view["reason"])
        self.assertIn("FROM `lumen`.`sales`.`orders`", view["sql"])
        self.assertEqual(self.run_checks(client).status_code, 409)

    def test_run_store_and_show(self):
        runner = FakeRunner({"row_count": "500", "c0": "0", "c1": "7", "c2": "2"})
        notifier = FakeNotifier()
        client = self.app(runner, notifier=notifier)
        self.assertTrue(client.get("/api/config").json()["data_checks"])
        client.put(f"{self.base}/notifications", json=dict(webhook=SLACK))
        before = client.get(f"{self.base}/checks", params=dict(table=ORDERS)).json()
        self.assertFalse(before["can_run"])
        self.assertIn("no data quality rules", before["reason"])
        self.assertEqual(self.run_checks(client).status_code, 409)

        self.rules(client, required=True, unique=True)
        self.rules(client, column="order_status", allowed=["OPEN", "SHIPPED"])
        r = self.run_checks(client)
        self.assertEqual(r.status_code, 200, r.text)
        view = r.json()
        sql, token = runner.calls[0]
        self.assertIsNone(token)  # single-user mode uses the server's own credentials
        self.assertEqual((view["latest"]["rows"], view["latest"]["failed"], view["stale"]), (500, 2, False))
        self.assertEqual(view["latest"]["run_by"], "local user")
        self.assertEqual(len(view["history"]), 1)

        cols = {c["column"]: c["checks"] for c in client.get(f"{self.base}/progress", params=dict(table=ORDERS)).json()["columns"]}
        self.assertEqual(cols["order_id"], [dict(label="Required, but empty", failing=0),
                                            dict(label="Unique, but repeated", failing=7)])
        self.assertEqual(cols["order_status"], [dict(label="Not an allowed value", failing=2)])
        self.assertEqual(cols["customer_id"], [])

        text = notifier.posts[-1][1]["text"]
        self.assertIn("Data checks on lumen.sales.orders found 2 rules broken in 500 rows", text)
        self.assertIn("order_id: Unique, but repeated (7 rows)", text)
        actions = [a["action"] for a in client.get(f"{self.base}/audit").json()]
        self.assertIn("checks_run", actions)

        self.rules(client, column="order_status", allowed=["OPEN"])
        self.assertTrue(client.get(f"{self.base}/checks", params=dict(table=ORDERS)).json()["stale"])

    def test_passing_run_sends_nothing(self):
        notifier = FakeNotifier()
        client = self.app(FakeRunner({"row_count": "10", "c0": "0"}), notifier=notifier)
        client.put(f"{self.base}/notifications", json=dict(webhook=SLACK))
        self.rules(client, required=True)
        self.assertTrue(self.run_checks(client).json()["latest"]["passed"])
        self.assertEqual(notifier.posts, [])

    def test_warehouse_errors_are_reported(self):
        client = self.app(FakeRunner(error="The check failed in the warehouse: TABLE_OR_VIEW_NOT_FOUND"))
        self.rules(client, required=True)
        r = self.run_checks(client)
        self.assertEqual(r.status_code, 502)
        self.assertIn("TABLE_OR_VIEW_NOT_FOUND", r.json()["detail"])
        self.assertIsNone(client.get(f"{self.base}/checks", params=dict(table=ORDERS)).json()["latest"])
        self.assertIn("check_failed", [a["action"] for a in client.get(f"{self.base}/audit").json()])

    def test_snowflake_tables_explain_themselves(self):
        client = self.app(FakeRunner())
        view = client.get(f"{self.base}/checks", params=dict(table="LUMEN_DW.CUSTOMER.CUSTOMER_PROFILE")).json()
        self.assertFalse(view["can_run"])
        self.assertIn("Snowflake", view["reason"])

    def test_signed_in_users_run_as_themselves(self):
        auth = AuthConfig(mode="proxy", admins={"ana@example.com"})
        runner = FakeRunner({"row_count": "1", "c0": "0"})
        client = self.app(runner, auth=auth)
        ana, mei = {"X-Forwarded-Email": "ana@example.com"}, {"X-Forwarded-Email": "mei@example.com"}
        client.post(f"{self.base}/members", json=dict(email="mei@example.com", role="viewer"), headers=ana)
        r = client.put(f"{self.base}/quality-rules", headers=ana, json=dict(
            target_table=ORDERS, target_column="order_id", author="x", required=True))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(client.get(f"{self.base}/checks", params=dict(table=ORDERS), headers=mei).json()["can_run"])
        self.assertEqual(self.run_checks(client, **mei).status_code, 403)
        missing = self.run_checks(client, **ana)
        self.assertEqual(missing.status_code, 409)
        self.assertIn("user authorization", missing.json()["detail"])
        ok = self.run_checks(client, **ana, **{"X-Forwarded-Access-Token": "user-token"})
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertEqual(runner.calls[-1][1], "user-token")
        self.assertEqual(ok.json()["latest"]["run_by"], "ana@example.com")
        self.assertNotIn("user-token", str(client.get(f"{self.base}/audit", headers=ana).json()))

        app_runner = FakeRunner({"row_count": "1", "c0": "0"})
        as_app = self.app(app_runner, auth=auth, check_auth="app")
        self.assertEqual(self.run_checks(as_app, **ana, **{"X-Forwarded-Access-Token": "user-token"}).status_code, 200)
        self.assertIsNone(app_runner.calls[-1][1])  # app mode never uses the person's token


if __name__ == "__main__":
    unittest.main()
