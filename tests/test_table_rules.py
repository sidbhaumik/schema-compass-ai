"""Table rules (driving table, joins, filters, keys) and the draft load SQL built from them."""
import io
import sqlite3
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from schema_compass.api import create_app
from schema_compass.catalog import Catalog
from schema_compass.feedback import FeedbackStore
from schema_compass.security import AuthConfig
from schema_compass.table_rules import is_expression, load_sql, needs_cast, normalize_rules
from schema_compass.workspace import Workspace

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "samples" / "retail-acquisition"
CSRF = {"X-Schema-Compass": "1"}
RULES = dict(target_table="returns", driving_table="RTN_TXN",
             joins=[dict(table="ORD_LN", type="left", on="RTN_TXN.ORD_NBR = ORD_LN.ORD_NBR AND RTN_TXN.SKU_ID = ORD_LN.SKU_ID")],
             filters="RTN_TXN.RTN_DT >= '2023-01-01'", key_columns=["return_id"], dedup_order="RTN_TXN.RTN_DT DESC",
             grain="Returned order line", notes="Legacy returns before 2023 stay in the archive.", author="ana")


class UnitTests(unittest.TestCase):
    def setUp(self):
        self.source = Catalog.from_csv(SAMPLE / "source_metadata.csv", "source")
        self.target = Catalog.from_csv(SAMPLE / "target_metadata.csv", "target").find_table("returns")

    def test_rules_are_checked_against_the_metadata(self):
        rules = normalize_rules(RULES, self.source, self.target)
        self.assertEqual(rules["driving_table"], "SNOWFLAKE:SRC_DW.SALES.RTN_TXN")
        self.assertEqual((rules["driving_alias"], rules["joins"][0]["alias"]), ("RTN_TXN", "ORD_LN"))
        for bad, message in [(dict(driving_table=""), "driving table"), (dict(driving_table="NOPE"), "not found"),
                             (dict(joins=[dict(table="ORD_LN", on="")]), "joins"),
                             (dict(joins=[dict(table="ORD_LN", type="cross", on="x")]), "type"),
                             (dict(joins=[dict(table="ORD_LN", alias="RTN_TXN", on="x")]), "used twice"),
                             (dict(joins=[dict(table="ORD_LN", alias="bad alias", on="x")]), "letters"),
                             (dict(key_columns=["nope"]), "not in"),
                             (dict(key_columns=[], dedup_order="x"), "key columns")]:
            with self.assertRaises(ValueError) as caught:
                normalize_rules(dict(RULES, **bad), self.source, self.target)
            self.assertIn(message, str(caught.exception).lower() if message.islower() else str(caught.exception))
        # Blank join rows from the form are ignored.
        self.assertEqual(len(normalize_rules(dict(RULES, joins=[dict(table=" ")]), self.source, self.target)["joins"]), 0)

    def test_expressions_and_casts(self):
        for text in ("COALESCE(RFND_AMT, 0)", "RFND_AMT * -1", "'UNKNOWN'", "UPPER(TRIM(RTN_RSN_CD))", "42"):
            self.assertTrue(is_expression(text), text)
        for text in ("Look up the SKU on the order line", "Use the refund amount from the finance feed.", ""):
            self.assertFalse(is_expression(text), text)
        self.assertFalse(needs_cast("NUMBER(18,0)", "BIGINT"))
        self.assertFalse(needs_cast("VARCHAR(20)", "STRING"))
        self.assertFalse(needs_cast("NUMBER(10,2)", "DECIMAL(10,2)"))
        self.assertTrue(needs_cast("NUMBER(10,2)", "DECIMAL(12,2)"))
        self.assertTrue(needs_cast("VARCHAR(10)", "DATE"))

    def test_sql_quotes_odd_names_and_needs_something_to_draft(self):
        with self.assertRaises(ValueError):
            load_sql(self.target, None, {}, self.source)
        rules = normalize_rules(dict(RULES, joins=[], dedup_order="", key_columns=[]), self.source, self.target)
        sql = load_sql(self.target, rules, {}, self.source)
        self.assertIn('CAST(NULL AS BIGINT) AS "return_id",  -- TODO not mapped yet', sql)
        self.assertIn("FROM SRC_DW.SALES.RTN_TXN AS RTN_TXN\nWHERE RTN_TXN.RTN_DT >= '2023-01-01';", sql)


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Workspace(self.tmp.name)
        self.project = self.ws.seed_demo(ROOT / "samples")
        self.client = TestClient(create_app(self.ws), headers=CSRF)
        self.base = f"/api/projects/{self.project.id}"

    def tearDown(self):
        self.tmp.cleanup()

    def decide(self, **body):
        response = self.client.post(f"{self.base}/feedback", json=dict(reviewer="qa", **body))
        self.assertEqual(response.status_code, 200, response.text)

    def map_returns(self):
        self.decide(target_table="returns", target_column="return_id", source_table="RTN_TXN", source_column="RTN_ID",
                    decision="approved", mapping_type="direct")
        self.decide(target_table="returns", target_column="refund_amount", source_table="RTN_TXN",
                    source_column="RFND_AMT", decision="approved", mapping_type="transformed",
                    transformation="COALESCE(RTN_TXN.RFND_AMT, 0)")
        self.decide(target_table="returns", target_column="product_id", source_table="ORD_LN", source_column="SKU_ID",
                    decision="approved", mapping_type="lookup", transformation="Take the SKU from the order line")
        self.decide(target_table="returns", target_column="return_reason", decision="no_source",
                    mapping_type="constant", transformation="'UNKNOWN'")

    def rules(self):
        return self.client.get(f"{self.base}/table-rules", params=dict(table="returns")).json()

    def test_suggestion_save_and_versions(self):
        self.assertIsNone(self.rules()["suggested"])  # nothing mapped yet
        self.map_returns()
        info = self.rules()
        self.assertIsNone(info["rules"])
        self.assertEqual(info["suggested"]["driving_table"], "SRC_DW.SALES.RTN_TXN")
        self.assertEqual([j["table"] for j in info["suggested"]["joins"]], ["SRC_DW.SALES.ORD_LN"])

        saved = self.client.put(f"{self.base}/table-rules", json=RULES)
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual((saved.json()["versions"], saved.json()["saved_by"], saved.json()["warnings"]), (1, "ana", []))
        bad = self.client.put(f"{self.base}/table-rules", json=dict(RULES, driving_table="NOPE"))
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(self.client.put(f"{self.base}/table-rules", json=dict(RULES, author="")).status_code, 400)

        # Dropping the join leaves a mapped field reading from a table nothing joins.
        again = self.client.put(f"{self.base}/table-rules", json=dict(RULES, joins=[], filters="ORD.X = 1")).json()
        self.assertEqual(again["versions"], 2)
        warnings = " ".join(again["warnings"])
        self.assertIn("product_id", warnings)
        self.assertIn("which isn't joined", warnings)
        self.assertIn("uses ORD", warnings)
        audit = self.client.get(f"{self.base}/audit").json()
        self.assertIn("table_rules_saved", {a["action"] for a in audit})

    def test_draft_sql(self):
        self.map_returns()
        self.assertEqual(self.client.put(f"{self.base}/table-rules", json=RULES).status_code, 200)
        res = self.client.get(f"{self.base}/load-sql", params=dict(table="returns"))
        self.assertEqual((res.status_code, res.headers["content-type"].split(";")[0]), (200, "text/plain"))
        sql = res.text
        self.assertIn("RTN_TXN.RTN_ID AS \"return_id\",", sql)                       # direct, no needless cast
        self.assertIn("COALESCE(RTN_TXN.RFND_AMT, 0) AS \"refund_amount\"", sql)      # transformation as written
        self.assertIn("ORD_LN.SKU_ID AS \"product_id\",  -- TODO lookup: Take the SKU", sql)  # prose stays a TODO
        self.assertIn("'UNKNOWN' AS \"return_reason\"", sql)
        self.assertIn("CAST(NULL AS DATE) AS \"return_date\"  -- TODO not mapped yet", sql)
        self.assertIn("LEFT JOIN SRC_DW.SALES.ORD_LN AS ORD_LN\n    ON RTN_TXN.ORD_NBR = ORD_LN.ORD_NBR", sql)
        self.assertIn("WHERE RTN_TXN.RTN_DT >= '2023-01-01'", sql)
        self.assertIn("QUALIFY ROW_NUMBER() OVER (PARTITION BY RTN_TXN.RTN_ID ORDER BY RTN_TXN.RTN_DT DESC) = 1;", sql)
        self.assertIn('GROUP BY "return_id"\nHAVING COUNT(*) > 1', sql)
        self.assertIn("SELECT COUNT(*) AS target_rows FROM lumen.sales.returns;", sql)
        self.assertIn("-- One row per: Returned order line", sql)
        download = self.client.get(f"{self.base}/load-sql", params=dict(table="returns", download=True))
        self.assertIn('filename="load_returns.sql"', download.headers["content-disposition"])
        self.assertEqual(self.client.get(f"{self.base}/load-sql", params=dict(table="orders")).status_code, 409)

    def test_suggested_draft_keeps_placeholder_joins_safe(self):
        self.map_returns()
        sql = self.client.get(f"{self.base}/load-sql", params=dict(table="returns")).text
        self.assertIn("No table rules saved yet", sql)
        self.assertIn("ON 1 = 0  -- TODO", sql)
        self.assertNotIn("TODO: how does this table join? (matches nothing until then);", sql)  # ; not in a comment

    def test_rules_in_the_s2t_workbook_and_it_still_imports_as_a_reference(self):
        self.map_returns()
        self.client.put(f"{self.base}/table-rules", json=RULES)
        data = self.client.get(f"{self.base}/approved.xlsx").content
        book = load_workbook(io.BytesIO(data))
        self.assertEqual(book.sheetnames[:2], ["Summary", "Table rules"])
        header = [c.value for c in book["Table rules"][1]]
        row = dict(zip(header, (c.value for c in book["Table rules"][2])))
        self.assertEqual(row["driving_table"], "SRC_DW.SALES.RTN_TXN AS RTN_TXN")
        self.assertTrue(row["joins"].startswith("LEFT JOIN SRC_DW.SALES.ORD_LN AS ORD_LN ON"))
        # The workbook goes into the next wave's project as a reference document.
        nxt = self.ws.create_from_sample(SAMPLE, name="Wave 2")
        up = TestClient(create_app(self.ws), headers=CSRF).post(
            f"/api/projects/{nxt.id}/knowledge", files=dict(file=("s2t_mapping.xlsx", data)))
        self.assertEqual(up.status_code, 200, up.text)
        self.assertEqual(up.json()["mappings"], 3)

    def test_viewers_cannot_save_rules_and_signed_in_users_save_as_themselves(self):
        auth = AuthConfig(mode="proxy", admins={"ana@example.com"})
        client = TestClient(create_app(self.ws, auth=auth), headers=dict(CSRF, **{"X-Forwarded-Email": "ana@example.com"}))
        saved = client.put(self.base + "/table-rules", json=dict(RULES, author="someone else")).json()
        self.assertEqual(saved["saved_by"], "ana@example.com")
        self.assertEqual(client.post(self.base + "/members", json=dict(email="vi@example.com", role="viewer")).status_code, 200)
        viewer = TestClient(create_app(self.ws, auth=auth), headers=dict(CSRF, **{"X-Forwarded-Email": "vi@example.com"}))
        self.assertIn(viewer.put(self.base + "/table-rules", json=RULES).status_code, (403,))


class MigrationTests(unittest.TestCase):
    def test_existing_decision_log_gets_the_rules_table(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fb.db"
            FeedbackStore(path)
            with sqlite3.connect(path) as db:
                db.execute("DROP TABLE table_rules")
            db.close()
            store = FeedbackStore(path)
            store.save_table_rules(target_table="T:t", rules=dict(joins=[]), author="a")
            self.assertEqual(store.table_rules()["T:t"]["versions"], 1)


if __name__ == "__main__":
    unittest.main()
