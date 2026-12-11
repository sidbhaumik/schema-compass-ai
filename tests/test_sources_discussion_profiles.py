"""Source browser and usage lookup, comments and assignment per field, and column profiles."""
import csv
import io
import sqlite3
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from schema_compass.api import create_app
from schema_compass.catalog import Catalog
from schema_compass.feedback import FeedbackStore
from schema_compass.profiles import normalize_profiles, profile_sql
from schema_compass.security import AuthConfig
from schema_compass.workspace import Workspace

ROOT = Path(__file__).resolve().parents[1]
CSRF = {"X-Schema-Compass": "1"}
PROFILE = """table_name,column_name,row_count,null_count,distinct_count,min_value,max_value,sample_values
RTN_TXN,RFND_AMT,1000,5,812,0.01,1999.99,12.50|5.00|99.99|=cmd()|1|2|3
SRC_DW.SALES.RTN_TXN,RTN_QTY,1000,,9,1,9,
RTN_TXN,NOT_A_COLUMN,1,0,1,,,
"""


class StoreTests(unittest.TestCase):
    def test_comments_and_assignments(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = FeedbackStore(Path(tmp) / "fb.db")
            store.add_comment(target_table="T:t", target_column="c", author="ana", body="  Which date?  ")
            store.add_comment(target_table="T:t", target_column="c", author="bo", body="Order date.")
            self.assertEqual([c["body"] for c in store.comments("T:t", "c")], ["Which date?", "Order date."])
            self.assertEqual(store.comment_summary()[("T:t", "c")]["total"], 2)
            for bad in (dict(author="", body="x"), dict(author="a", body="  "), dict(author="a", body="x" * 2001)):
                with self.assertRaises(ValueError):
                    store.add_comment(target_table="T:t", target_column="c", **bad)
            store.assign(target_table="T:t", target_column="c", assignee="ana", assigned_by="bo")
            store.assign(target_table="T:t", target_column="c", assignee="cy", assigned_by="bo")
            store.assign(target_table="T:t", target_column="d", assignee="ana", assigned_by="bo")
            store.assign(target_table="T:t", target_column="d", assignee="", assigned_by="bo")  # unassigned
            self.assertEqual({k: v["assignee"] for k, v in store.assignments().items()}, {("T:t", "c"): "cy"})

    def test_existing_decision_log_gets_discussion_tables(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fb.db"
            FeedbackStore(path)
            with sqlite3.connect(path) as db:
                db.execute("DROP TABLE comments")
                db.execute("DROP TABLE assignments")
            db.close()
            store = FeedbackStore(path)
            store.add_comment(target_table="T:t", target_column="", author="a", body="table-level note")
            self.assertEqual(len(store.comments("T:t", None)), 1)


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.source = Catalog.from_csv(ROOT / "samples" / "retail-acquisition" / "source_metadata.csv", "source")

    def test_profiles_match_metadata_and_stay_small(self):
        rows = list(csv.DictReader(io.StringIO(PROFILE)))
        profiles, report = normalize_profiles(rows, self.source)
        self.assertEqual((report["columns"], report["unmatched"]), (2, 1))
        refund = profiles["SNOWFLAKE:SRC_DW.SALES.RTN_TXN|RFND_AMT"]
        self.assertEqual(refund["null_pct"], 0.5)  # from null_count / row_count
        self.assertEqual(len(refund["samples"]), 5)
        self.assertIsNone(profiles["SNOWFLAKE:SRC_DW.SALES.RTN_TXN|RTN_QTY"]["null_pct"])
        with self.assertRaises(ValueError):
            normalize_profiles([dict(table_name="RTN_TXN", column_name="RFND_AMT")], self.source)  # no statistics
        with self.assertRaises(ValueError):
            normalize_profiles([dict(table_name="NOPE", column_name="X", row_count=1)], self.source)

    def test_null_rate_as_fraction(self):
        profiles, _ = normalize_profiles([dict(table="RTN_TXN", column="RFND_AMT", null_rate="0.25")], self.source)
        self.assertEqual(profiles["SNOWFLAKE:SRC_DW.SALES.RTN_TXN|RFND_AMT"]["null_pct"], 25.0)

    def test_profile_sql_quotes_for_each_platform(self):
        table = self.source.find_table("RTN_TXN")
        sql = profile_sql(table)
        self.assertIn('COUNT(DISTINCT "RFND_AMT")', sql)
        self.assertEqual(sql.count("UNION ALL"), len(table.columns) - 1)
        table.platform = "DATABRICKS"
        table.columns[0].name = "odd`name"
        self.assertIn("COUNT(DISTINCT `odd``name`)", profile_sql(table))
        table.columns[1].name = "it's"
        self.assertIn(r"'it\'s' AS column_name", profile_sql(table))


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Workspace(self.tmp.name)
        self.project = self.ws.seed_demo(ROOT / "samples")
        self.client = TestClient(create_app(self.ws), headers=CSRF)
        self.base = f"/api/projects/{self.project.id}"

    def tearDown(self):
        self.tmp.cleanup()

    def post(self, path, **body):
        return self.client.post(self.base + path, json=body)

    def test_source_usage(self):
        hit = next(h for h in self.client.get(f"{self.base}/sources", params=dict(q="rfnd")).json()
                   if h["column"] == "RFND_AMT")
        ok = self.post("/feedback", target_table="returns", target_column="refund_amount", source_table=hit["table_id"],
                       source_column="RFND_AMT", decision="approved", reviewer="qa", mapping_type="combined",
                       extra_sources=["RTN_TXN.RTN_QTY"], transformation="RFND_AMT * 1")
        self.assertEqual(ok.status_code, 200, ok.text)
        self.post("/feedback", target_table="returns", target_column="return_reason", source_table=hit["table_id"],
                  source_column="RFND_AMT", decision="rejected", reviewer="qa")  # rejections don't count

        tables = {t["table"]: t for t in self.client.get(f"{self.base}/source-usage").json()}
        rtn = tables[hit["table"]]
        self.assertEqual((rtn["used"], rtn["unused"]), (2, rtn["columns"] - 2))
        detail = self.client.get(f"{self.base}/source-usage", params=dict(table=hit["table_id"])).json()
        feeds = {c["name"]: c["feeds"] for c in detail["columns"]}
        self.assertEqual([(f["target_column"], f["role"]) for f in feeds["RFND_AMT"]], [("refund_amount", "primary")])
        self.assertEqual([(f["target_column"], f["role"]) for f in feeds["RTN_QTY"]], [("refund_amount", "additional")])
        self.assertEqual(self.client.get(f"{self.base}/source-usage", params=dict(table="NOPE")).status_code, 404)

        rows = list(csv.DictReader(io.StringIO(self.client.get(f"{self.base}/source-usage.csv").text)))
        self.assertEqual(len([r for r in rows if r["status"] != "unused"]), 2)
        self.assertEqual(len(rows), len(self.project.engine().source.columns))  # two used columns, one use each

    def test_comments_assignment_and_my_fields(self):
        said = self.post("/comments", target_table="returns", target_column="return_reason",
                         body="Free text or the code?", author="ana")
        self.assertEqual(said.status_code, 200, said.text)
        self.assertEqual(said.json()["comments"][0]["author"], "ana")
        self.assertEqual(self.post("/comments", target_table="returns", target_column="return_reason",
                                   body="x").status_code, 400)  # no name in single-user mode
        self.assertEqual(self.post("/comments", target_table="returns", target_column="nope", body="x",
                                   author="ana").status_code, 400)
        given = self.post("/assign", target_table="returns", target_column="return_reason", assignee="bo", by="ana")
        self.assertEqual(given.json()["assignee"]["assignee"], "bo")
        self.post("/assign", target_table="returns", target_column="refund_amount", assignee="cy", by="ana")

        mine = self.client.get(f"{self.base}/assigned", params=dict(to="BO")).json()
        self.assertEqual([(a["target_column"], a["comments"]) for a in mine], [("return_reason", 1)])
        self.assertEqual(len(self.client.get(f"{self.base}/assigned").json()), 2)

        match = self.post("/match", table="returns", column="return_reason").json()
        self.assertEqual(match["discussion"]["assignee"]["assignee"], "bo")
        detail = self.client.get(f"{self.base}/progress", params=dict(table="returns")).json()
        reason = next(c for c in detail["columns"] if c["column"] == "return_reason")
        self.assertEqual((reason["assignee"], reason["comments"]), ("bo", 1))

        self.post("/feedback", target_table="returns", target_column="return_reason", decision="no_source", reviewer="bo")
        self.assertEqual(self.client.get(f"{self.base}/assigned", params=dict(to="bo")).json(), [])  # settled
        self.assertEqual(len(self.client.get(f"{self.base}/assigned",
                                             params=dict(to="bo", include_done=True)).json()), 1)

    def test_signed_in_users_act_as_themselves(self):
        auth = AuthConfig(mode="proxy", admins={"ana@example.com"})
        client = TestClient(create_app(self.ws, auth=auth),
                            headers=dict(CSRF, **{"X-Forwarded-Email": "ana@example.com"}))
        said = client.post(self.base + "/comments", json=dict(target_table="returns", target_column="return_reason",
                                                              body="Checking", author="someone else")).json()
        self.assertEqual(said["comments"][0]["author"], "ana@example.com")
        bad = client.post(self.base + "/assign", json=dict(target_table="returns", target_column="return_reason",
                                                           assignee="bo"))
        self.assertEqual(bad.status_code, 400)  # an email address, behind sign-in
        ok = client.post(self.base + "/assign", json=dict(target_table="returns", target_column="return_reason",
                                                          assignee="bo@example.com")).json()
        self.assertEqual(ok["assignee"]["assigned_by"], "ana@example.com")

    def test_profile_upload_shows_on_candidates(self):
        up = self.client.post(f"{self.base}/profiles/source", files=dict(file=("profile.csv", PROFILE)))
        self.assertEqual(up.status_code, 200, up.text)
        self.assertEqual(up.json()["columns"], 2)
        self.assertEqual(self.client.get(self.base).json()["source_profile_report"]["unmatched"], 1)
        match = self.post("/match", table="returns", column="refund_amount").json()
        refund = next(c for c in match["candidates"] if c["source_column"]["name"] == "RFND_AMT")
        self.assertEqual(refund["profile"]["distinct_count"], 812)
        self.assertEqual(self.client.post(f"{self.base}/profiles/source",
                                          files=dict(file=("p.txt", "x"))).status_code, 400)
        sql = self.client.get(f"{self.base}/profile-sql", params=dict(table="RTN_TXN"))
        self.assertEqual((sql.status_code, sql.headers["content-type"].split(";")[0]), (200, "text/plain"))
        self.assertEqual(self.client.delete(f"{self.base}/profiles/source").status_code, 200)
        self.assertEqual(self.client.delete(f"{self.base}/profiles/source").status_code, 404)
        match = self.post("/match", table="returns", column="refund_amount").json()
        self.assertFalse(any(c.get("profile") for c in match["candidates"]))


if __name__ == "__main__":
    unittest.main()
