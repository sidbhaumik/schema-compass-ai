"""Field-level data quality rules: validation, Draft SQL checks, exports and sign-offs."""
import io
import sqlite3
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from schema_compass.api import create_app
from schema_compass.feedback import FeedbackStore
from schema_compass.quality import check_columns, normalize, suggestions, summary
from schema_compass.workspace import Workspace

ROOT = Path(__file__).resolve().parents[1]
CSRF = {"X-Schema-Compass": "1"}


class UnitTests(unittest.TestCase):
    def test_normalize(self):
        rules = normalize(dict(required=True, allowed=["A", " A ", "B", ""], min="0", max="10.5", note="x"), "DECIMAL(10,2)")
        self.assertEqual((rules["allowed"], rules["min"], rules["max"]), (["A", "B"], "0", "10.5"))
        self.assertEqual(normalize(dict(note=""), "INT"), {})
        self.assertEqual(normalize(dict(min="2024-01-01"), "DATE")["min"], "2024-01-01")
        for body, data_type, message in [(dict(min="ten"), "INT", "number"),
                                         (dict(min="5", max="1"), "INT", "greater"),
                                         (dict(min="01/02/2024"), "DATE", "YYYY-MM-DD"),
                                         (dict(min="1"), "BOOLEAN", "doesn't apply"),
                                         (dict(pattern="[A-"), "STRING", "regular expression"),
                                         (dict(max_length=0), "STRING", "between"),
                                         (dict(max_length="x"), "STRING", "whole number"),
                                         (dict(note="why"), "STRING", "note alone")]:
            with self.assertRaises(ValueError) as caught:
                normalize(body, data_type)
            self.assertIn(message, str(caught.exception))

    def test_summary(self):
        self.assertEqual(summary(dict(required=True, unique=True, allowed=["A"], min="1", max_length=5)),
                         "required, unique, 1 allowed value, at least 1, up to 5 characters")
        self.assertEqual(summary({}), "")

    def test_check_columns_per_dialect(self):
        rules = dict(required=True, unique=True, allowed=["A", "O'K"], pattern="[A-Z]+", min="2020-01-01", max_length=None)
        snow = check_columns("Status Code", '"Status Code"', rules, "DATE", "SNOWFLAKE")
        self.assertIn('SUM(CASE WHEN "Status Code" IS NULL THEN 1 ELSE 0 END) AS status_code_missing', snow)
        self.assertIn('COUNT("Status Code") - COUNT(DISTINCT "Status Code") AS status_code_duplicates', snow)
        self.assertIn("REGEXP_LIKE(CAST(\"Status Code\" AS VARCHAR), '[A-Z]+')", "\n".join(snow))
        self.assertIn("< DATE '2020-01-01'", "\n".join(snow))
        bricks = "\n".join(check_columns("code", "`code`", dict(required=True, pattern="[A-Z]+", allowed=["O'K"]),
                                         "STRING", "DATABRICKS"))
        self.assertIn("`code` IS NULL OR TRIM(`code`) = ''", bricks)
        self.assertIn("`code` RLIKE '^([A-Z]+)$'", bricks)
        self.assertIn(r"NOT IN ('O\'K')", bricks)
        self.assertIn("NOT IN (1, 2)", "\n".join(check_columns("n", "n", dict(allowed=["1", "2"]), "INT", "SNOWFLAKE")))

    def test_check_columns_escape_quotes_per_platform(self):
        # Databricks joins adjacent literals ('O''K' reads as OK), so quotes and backslashes take a backslash.
        rules = dict(allowed=["O'K", r"A\B"], pattern=r"\d+'s", min="A'", max="Z")
        bricks = "\n".join(check_columns("code", "`code`", rules, "STRING", "DATABRICKS"))
        self.assertIn(r"NOT IN ('O\'K', 'A\\B')", bricks)
        self.assertIn(r"`code` RLIKE '^(\\d+\'s)$'", bricks)
        self.assertIn(r"`code` < 'A\''", bricks)
        snow = "\n".join(check_columns("code", "code", rules, "STRING", "SNOWFLAKE"))
        self.assertIn(r"NOT IN ('O''K', 'A\B')", snow)
        self.assertIn(r"REGEXP_LIKE(code, '\d+''s')", snow)
        self.assertIn("code < 'A'''", snow)

    def test_suggestions(self):
        got = suggestions(dict(null_pct=0, row_count=50, distinct_count=50, min_value="1", max_value="99"), None, "INT")
        self.assertEqual([s["rule"] for s in got], ["required", "unique", "min", "max"])
        mapped = suggestions({}, dict(entries=[dict(source="A", target="Active"), dict(source="B", target="Active")],
                                      default_kind="value", default_value="Other"), "STRING")
        self.assertEqual(mapped[0]["value"], ["Active", "Other"])
        self.assertEqual(suggestions({}, dict(entries=[dict(source="A", target="X")], default_kind="keep"), "STRING"), [])


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Workspace(self.tmp.name)
        self.project = self.ws.seed_demo(ROOT / "samples")
        self.client = TestClient(create_app(self.ws), headers=CSRF)
        self.base = f"/api/projects/{self.project.id}"
        response = self.client.post(f"{self.base}/feedback", json=dict(
            reviewer="qa", target_table="returns", target_column="return_id", source_table="RTN_TXN",
            source_column="RTN_ID", decision="approved"))
        self.assertEqual(response.status_code, 200, response.text)

    def tearDown(self):
        self.tmp.cleanup()

    def save(self, column="return_id", author="ana", **rules):
        return self.client.put(f"{self.base}/quality-rules", json=dict(target_table="returns", target_column=column,
                                                                       author=author, **rules))

    def test_save_view_versions_and_clear(self):
        view = self.client.get(f"{self.base}/quality-rules", params=dict(table="returns", column="return_id")).json()
        self.assertIsNone(view["rules"])
        saved = self.save(required=True, unique=True)
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(saved.json()["summary"], "required, unique")
        self.assertEqual(self.save(column="refund_amount", min="ten").status_code, 400)
        self.assertEqual(self.save(required=True, author="").status_code, 400)
        self.assertEqual(self.save(required=True).json()["rules"]["versions"], 2)

        match = self.client.post(f"{self.base}/match", json=dict(table="returns", column="return_id")).json()
        self.assertEqual(match["recorded"]["quality"], "required")
        detail = self.client.get(f"{self.base}/progress", params=dict(table="returns")).json()
        self.assertEqual(next(c for c in detail["columns"] if c["column"] == "return_id")["quality"], "required")
        self.assertIsNone(self.save().json()["rules"])  # nothing set clears the rules
        self.assertIn("quality_rules_saved", {a["action"] for a in self.client.get(f"{self.base}/audit").json()})

    def test_warnings_and_profile_suggestions(self):
        warned = self.save(column="return_date", required=True).json()
        self.assertIn("isn't mapped yet", warned["warnings"][0])
        profile = "table_name,column_name,row_count,null_pct,distinct_count\nRTN_TXN,RTN_ID,100,0,100\n"
        self.client.post(f"{self.base}/profiles/source", files=dict(file=("p.csv", profile)))
        view = self.client.get(f"{self.base}/quality-rules", params=dict(table="returns", column="return_id")).json()
        self.assertEqual([s["rule"] for s in view["suggested"]], ["required", "unique"])

    def test_draft_sql_checks(self):
        self.save(required=True, unique=True)
        self.save(column="refund_amount", min="0", max="10000")
        self.save(column="return_date", required=True)
        sql = self.client.get(f"{self.base}/load-sql", params=dict(table="returns")).text
        self.assertIn("-- Warning: return_date is required but nothing fills it yet", sql)
        check = sql[sql.index("Data quality rules. Every count should be 0."):]
        self.assertIn('COUNT("return_id") - COUNT(DISTINCT "return_id") AS return_id_duplicates', check)
        self.assertIn('SUM(CASE WHEN "refund_amount" > 10000 THEN 1 ELSE 0 END) AS refund_amount_above_max', check)
        self.assertIn("\nFROM load;", check)

    def test_excel_and_sign_off(self):
        self.save(required=True, unique=True, note="Primary key")
        sheet = load_workbook(io.BytesIO(self.client.get(f"{self.base}/approved.xlsx").content))["Data quality rules"]
        row = dict(zip([c.value for c in sheet[1]], [c.value for c in sheet[2]]))
        self.assertEqual((row["target_column"], row["required"], row["unique"], row["note"]),
                         ("return_id", "yes", "yes", "Primary key"))
        for column in ("order_id", "product_id", "return_quantity", "return_reason", "refund_amount", "return_date"):
            self.client.post(f"{self.base}/feedback", json=dict(target_table="returns", target_column=column,
                                                                decision="no_source", reviewer="qa"))
        self.assertEqual(self.client.post(f"{self.base}/signoffs", json=dict(target_table="returns", by="ana")).status_code, 200)
        self.save(required=True)
        state = self.client.get(f"{self.base}/signoffs", params=dict(table="returns")).json()["state"]
        self.assertEqual(state["changes"], ["return_id: quality rules required, unique → required."])
        book = load_workbook(io.BytesIO(self.client.get(f"{self.base}/signoffs/1.xlsx", params=dict(table="returns")).content))
        frozen = book.worksheets[1]  # the table's fields, after the Sign-off sheet
        header = [c.value for c in frozen[1]]
        first = dict(zip(header, [c.value for c in frozen[2]]))
        self.assertEqual(first["quality_rules"], "required; unique")


class MigrationTests(unittest.TestCase):
    def test_existing_decision_log_gets_the_rules_table(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fb.db"
            FeedbackStore(path)
            db = sqlite3.connect(path)
            db.execute("DROP TABLE quality_rules")
            db.commit()
            db.close()
            store = FeedbackStore(path)
            store.save_quality_rules(target_table="T:t", target_column="c", rules=dict(required=True), author="a")
            self.assertTrue(store.quality_rules()[("T:t", "c")]["required"])


if __name__ == "__main__":
    unittest.main()
