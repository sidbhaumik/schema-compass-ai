"""Value mappings: source codes to target values, in Draft SQL, exports and sign-offs."""
import io
import sqlite3
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook

from schema_compass.api import create_app
from schema_compass.feedback import FeedbackStore
from schema_compass.catalog import Catalog, Column, Table
from schema_compass.table_rules import load_sql
from schema_compass.value_maps import case_expression, literal, normalize, parse_rows, quote_text, source_list
from schema_compass.workspace import Workspace

ROOT = Path(__file__).resolve().parents[1]
CSRF = {"X-Schema-Compass": "1"}
REASONS = [dict(source="DMG", target="Damaged"), dict(source="WRG", target="Wrong item"), dict(source="O'K", target="Changed mind")]


class UnitTests(unittest.TestCase):
    def test_normalize(self):
        vm = normalize(REASONS + [dict(source=" ", target="")], "value", "Other")
        self.assertEqual((len(vm["entries"]), vm["default_kind"], vm["default_value"]), (3, "value", "Other"))
        self.assertEqual(normalize([], "null")["entries"], [])
        for entries, kind, value, message in [([dict(source="A", target="")], "null", "", "becomes"),
                                              ([dict(source="", target="X")], "null", "", "source value"),
                                              ([dict(source="A", target="X")] * 2, "null", "", "twice"),
                                              ([dict(source="A", target="X")], "value", "", "Enter the value"),
                                              ([dict(source="A", target="X")], "maybe", "", "choose"),
                                              ([dict(source="A" * 201, target="X")], "null", "", "limited")]:
            with self.assertRaises(ValueError) as caught:
                normalize(entries, kind, value)
            self.assertIn(message, str(caught.exception))

    def test_literals_and_case(self):
        self.assertEqual(literal("1", "INT"), "1")
        self.assertEqual(literal("1", "VARCHAR(2)"), "'1'")
        self.assertEqual(literal("true", "BOOLEAN"), "TRUE")
        self.assertEqual(literal("O'K", "STRING"), "'O''K'")
        flag = case_expression("T.FLG", normalize([dict(source="Y", target="true"), dict(source="N", target="false")]),
                               "CHAR(1)", "BOOLEAN")
        self.assertEqual(flag, "CASE T.FLG\n        WHEN 'Y' THEN TRUE\n        WHEN 'N' THEN FALSE\n        ELSE NULL\n    END")
        kept = case_expression("T.CD", normalize([dict(source="1", target="10")], "keep"), "NUMBER(2,0)", "INT")
        self.assertTrue(kept.startswith("CAST(CASE T.CD\n        WHEN 1 THEN 10") and kept.endswith("ELSE T.CD\n    END AS INT)"))

    def test_quotes_per_platform(self):
        # Snowflake doubles a quote. Databricks joins adjacent literals ('O''K' reads as OK), so it uses \' and \\.
        self.assertEqual(quote_text("O'K"), "'O''K'")
        self.assertEqual(quote_text(r"C:\dir", "SNOWFLAKE"), r"'C:\dir'")
        self.assertEqual(quote_text("O'K", "DATABRICKS"), r"'O\'K'")
        self.assertEqual(quote_text(r"C:\dir\'", "DATABRICKS"), r"'C:\\dir\\\''")
        self.assertEqual(literal("O'K", "STRING", "DATABRICKS"), r"'O\'K'")
        self.assertEqual(literal("7", "INT", "DATABRICKS"), "7")
        vm = normalize([dict(source="O'K", target="Fine"), dict(source="N", target="Don't")], "value", "It's other")
        self.assertEqual(case_expression("t.cd", vm, "STRING", "STRING", "DATABRICKS"),
                         "CASE t.cd\n        WHEN 'O\\'K' THEN 'Fine'\n        WHEN 'N' THEN 'Don\\'t'\n"
                         "        ELSE 'It\\'s other'\n    END")
        self.assertEqual(case_expression("t.cd", vm, "STRING", "STRING"),
                         "CASE t.cd\n        WHEN 'O''K' THEN 'Fine'\n        WHEN 'N' THEN 'Don''t'\n"
                         "        ELSE 'It''s other'\n    END")
        self.assertEqual(source_list(vm, "STRING", "DATABRICKS"), r"'O\'K', 'N'")
        self.assertEqual(source_list(vm, "STRING"), "'O''K', 'N'")

    def test_load_sql_quotes_for_the_source_platform(self):
        vm = normalize([dict(source="O'K", target="Fine")])
        for platform, expected in (("DATABRICKS", r"'O\'K'"), ("SNOWFLAKE", "'O''K'")):
            source = Catalog([Table("raw.orders", platform, columns=[Column("cd", data_type="STRING")])])
            target = Table("dw.orders", platform, columns=[Column("status", data_type="STRING")])
            statuses = {(target.id, "status"): dict(status="mapped", source_table=source.tables[0].id,
                                                    source_column="cd", mapping_type="lookup")}
            sql = load_sql(target, None, statuses, source, {(target.id, "status"): vm})
            self.assertIn(f"WHEN {expected} THEN 'Fine'", sql)
            self.assertIn(f"NOT IN ({expected})", sql)

    def test_parse_rows(self):
        rows = parse_rows([{"Source Code": "A", "Maps To": "Active"}])
        self.assertEqual(rows, [dict(source="A", target="Active")])
        with self.assertRaises(ValueError):
            parse_rows([dict(code="A")])


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Workspace(self.tmp.name)
        self.project = self.ws.seed_demo(ROOT / "samples")
        self.client = TestClient(create_app(self.ws), headers=CSRF)
        self.base = f"/api/projects/{self.project.id}"
        for body in (dict(target_column="return_id", source_table="RTN_TXN", source_column="RTN_ID", decision="approved"),
                     dict(target_column="return_reason", source_table="RTN_TXN", source_column="RTN_RSN_CD",
                          decision="approved", mapping_type="lookup", transformation="Translate the reason codes")):
            response = self.client.post(f"{self.base}/feedback", json=dict(reviewer="qa", target_table="returns", **body))
            self.assertEqual(response.status_code, 200, response.text)

    def tearDown(self):
        self.tmp.cleanup()

    def save(self, entries=REASONS, **kw):
        return self.client.put(f"{self.base}/value-map", json=dict(dict(target_table="returns", target_column="return_reason",
                                                                       entries=entries, author="ana"), **kw))

    def view(self):
        return self.client.get(f"{self.base}/value-map", params=dict(table="returns", column="return_reason")).json()

    def test_save_view_and_versions(self):
        empty = self.view()
        self.assertIsNone(empty["value_map"])
        self.assertEqual(empty["source"]["column"], "RTN_RSN_CD")
        saved = self.save(default_kind="value", default_value="Other")
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(saved.json()["summary"], "3 values, others become Other")
        self.assertEqual(self.save(entries=[dict(source="A", target="")]).status_code, 400)
        self.assertEqual(self.save(author="").status_code, 400)
        self.assertEqual(self.client.put(f"{self.base}/value-map", json=dict(
            target_table="returns", target_column="nope", entries=REASONS, author="a")).status_code, 400)
        self.assertEqual(self.save(entries=REASONS[:1]).json()["value_map"]["versions"], 2)

        match = self.client.post(f"{self.base}/match", json=dict(table="returns", column="return_reason")).json()
        self.assertEqual(match["recorded"]["value_map"], "1 value, others empty")
        detail = self.client.get(f"{self.base}/progress", params=dict(table="returns")).json()
        self.assertEqual(next(c for c in detail["columns"] if c["column"] == "return_reason")["value_map"],
                         "1 value, others empty")
        cleared = self.save(entries=[]).json()
        self.assertIsNone(cleared["value_map"])
        self.assertIn("value_map_saved", {a["action"] for a in self.client.get(f"{self.base}/audit").json()})

    def test_profile_examples_are_suggested(self):
        profile = "table_name,column_name,row_count,sample_values\nRTN_TXN,RTN_RSN_CD,100,DMG|WRG|LATE\n"
        self.assertEqual(self.client.post(f"{self.base}/profiles/source",
                                          files=dict(file=("p.csv", profile))).status_code, 200)
        self.save(entries=REASONS[:1])
        self.assertEqual(self.view()["suggested"], ["WRG", "LATE"])

    def test_draft_sql_uses_the_mapping_and_checks_coverage(self):
        self.save(default_kind="value", default_value="Other")
        sql = self.client.get(f"{self.base}/load-sql", params=dict(table="returns")).text
        self.assertIn("CASE RTN_TXN.RTN_RSN_CD\n        WHEN 'DMG' THEN 'Damaged'", sql)
        self.assertIn("ELSE 'Other'\n    END AS \"return_reason\",  -- value mapping: 3 values, others become Other", sql)
        self.assertNotIn("TODO lookup", sql)  # the mapping replaces the prose rule
        self.assertIn("Source values for return_reason that its value mapping doesn't list", sql)
        self.assertIn("AND RTN_TXN.RTN_RSN_CD NOT IN ('DMG', 'WRG', 'O''K')\nGROUP BY RTN_TXN.RTN_RSN_CD", sql)

    def test_import_export_and_s2t_tab(self):
        book = Workbook()
        book.active.append(["source_value", "target_value"])
        for e in REASONS:
            book.active.append([e["source"], e["target"]])
        buffer = io.BytesIO()
        book.save(buffer)
        up = self.client.post(f"{self.base}/value-map/import", data=dict(table="returns", column="return_reason", author="ana"),
                              files=dict(file=("codes.xlsx", buffer.getvalue())))
        self.assertEqual(up.status_code, 200, up.text)
        self.assertEqual(len(up.json()["value_map"]["entries"]), 3)
        bad = self.client.post(f"{self.base}/value-map/import", data=dict(table="returns", column="return_reason", author="a"),
                               files=dict(file=("x.csv", "code\nA\n")))
        self.assertEqual(bad.status_code, 400)

        csv_text = self.client.get(f"{self.base}/value-map.csv", params=dict(table="returns", column="return_reason")).text
        self.assertEqual(csv_text.splitlines()[:2], ["source_value,target_value", "DMG,Damaged"])

        data = self.client.get(f"{self.base}/approved.xlsx").content
        sheet = load_workbook(io.BytesIO(data))["Value mappings"]
        header = [c.value for c in sheet[1]]
        first = dict(zip(header, (c.value for c in sheet[2])))
        self.assertEqual((first["reads_from"], first["source_value"], first["other_values"]),
                         ("SRC_DW.SALES.RTN_TXN.RTN_RSN_CD", "DMG", "others empty"))
        # Reloaded as a reference in the next wave, the value tab isn't read as extra mappings.
        nxt = self.ws.create_from_sample(ROOT / "samples" / "retail-acquisition", name="Wave 2")
        ref = self.client.post(f"/api/projects/{nxt.id}/knowledge", files=dict(file=("s2t.xlsx", data))).json()
        self.assertEqual(ref["mappings"], 2)

    def test_sign_off_freezes_the_mapping(self):
        for column in ("order_id", "product_id", "return_quantity", "refund_amount", "return_date"):
            self.client.post(f"{self.base}/feedback", json=dict(target_table="returns", target_column=column,
                                                                decision="no_source", reviewer="qa"))
        self.save()
        self.assertEqual(self.client.post(f"{self.base}/signoffs", json=dict(target_table="returns", by="ana")).status_code, 200)
        self.save(entries=REASONS[:2])
        state = self.client.get(f"{self.base}/signoffs", params=dict(table="returns")).json()["state"]
        self.assertEqual(state["changes"], ["return_reason: value mapping 3 values, others empty → 2 values, others empty."])
        book = load_workbook(io.BytesIO(self.client.get(f"{self.base}/signoffs/1.xlsx", params=dict(table="returns")).content))
        self.assertEqual(book["Value mappings"].max_row, 4)  # header + the three values signed off


class MigrationTests(unittest.TestCase):
    def test_existing_decision_log_gets_the_value_map_table(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fb.db"
            FeedbackStore(path)
            with sqlite3.connect(path) as db:
                db.execute("DROP TABLE value_maps")
            db.close()
            store = FeedbackStore(path)
            store.save_value_map(target_table="T:t", target_column="c", value_map=normalize(REASONS), author="a")
            self.assertEqual(len(store.value_maps()[("T:t", "c")]["entries"]), 3)


if __name__ == "__main__":
    unittest.main()
