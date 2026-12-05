"""Excel exports and imports, and warnings for decisions that re-uploaded metadata no longer supports."""
import csv
import io
import sqlite3
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from schema_compass.api import create_app
from schema_compass.feedback import FeedbackStore
from schema_compass.workspace import Workspace

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "samples" / "retail-acquisition"
CSRF = {"X-Schema-Compass": "1"}


def edited_csv(path: Path, drop=(), retype=None) -> bytes:
    """The sample metadata with some columns removed and some data types changed."""
    with path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    fields = list(rows[0])
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=fields)
    writer.writeheader()
    for row in rows:
        if row["COLUMN_PHYSICAL_NAME"] in drop:
            continue
        if retype and row["COLUMN_PHYSICAL_NAME"] in retype:
            row["COLUMN_DATATYPE"] = retype[row["COLUMN_PHYSICAL_NAME"]]
        writer.writerow(row)
    return out.getvalue().encode()


class TypeColumnMigrationTests(unittest.TestCase):
    def test_decision_log_without_type_columns_gets_them(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fb.db"
            FeedbackStore(path).record(target_table="T:t", target_column="c", source_table="S:s", source_column="x",
                                       decision="approved", reviewer="qa")
            with sqlite3.connect(path) as db:  # a v1.4 log, before the type columns existed
                db.execute("ALTER TABLE decisions DROP COLUMN target_datatype")
                db.execute("ALTER TABLE decisions DROP COLUMN source_datatype")
            db.close()
            store = FeedbackStore(path)
            self.assertEqual(store.field_statuses()[("T:t", "c")]["target_datatype"], "")
            store.record(target_table="T:t", target_column="d", decision="no_source", reviewer="qa",
                         target_datatype="INT")
            self.assertEqual(store.field_statuses()[("T:t", "d")]["target_datatype"], "INT")


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        ws = Workspace(self.tmp.name)
        self.project = ws.seed_demo(ROOT / "samples")
        self.client = TestClient(create_app(ws), headers=CSRF)
        self.base = f"/api/projects/{self.project.id}"

    def tearDown(self):
        self.tmp.cleanup()

    def decide(self, **body):
        response = self.client.post(f"{self.base}/feedback", json=dict(reviewer="qa", **body))
        self.assertEqual(response.status_code, 200, response.text)

    def refund_source(self):
        return next(h for h in self.client.get(f"{self.base}/sources", params=dict(q="rfnd")).json()
                    if h["column"] == "RFND_AMT")

    def upload(self, side, data):
        response = self.client.post(f"{self.base}/metadata/{side}", files=dict(file=(f"{side}.csv", data)),
                                    data=dict(platform="SNOWFLAKE" if side == "source" else "DATABRICKS"))
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_reuploaded_metadata_flags_stale_decisions(self):
        hit = self.refund_source()
        self.decide(target_table="returns", target_column="refund_amount", source_table=hit["table_id"],
                    source_column="RFND_AMT", decision="approved")
        self.decide(target_table="customer_reviews", target_column="review_text", decision="no_source")
        self.assertEqual(self.client.get(f"{self.base}/stale").json(), [])

        report = self.upload("source", edited_csv(SAMPLE / "source_metadata.csv", drop={"RFND_AMT"}))
        self.assertEqual(report["stale_decisions"], 1)
        self.upload("target", edited_csv(SAMPLE / "target_metadata.csv", drop={"review_text"},
                                         retype={"refund_amount": "DECIMAL(12,2)"}))
        stale = {x["target_column"]: x for x in self.client.get(f"{self.base}/stale").json()}
        self.assertEqual(set(stale), {"refund_amount", "review_text"})
        problems = " ".join(stale["refund_amount"]["problems"])
        self.assertIn("RFND_AMT is no longer", problems)
        self.assertIn("from DECIMAL(10,2) to DECIMAL(12,2)", problems)
        self.assertIn("no longer in", stale["review_text"]["problems"][0])

        match = self.client.post(f"{self.base}/match", json=dict(table="returns", column="refund_amount")).json()
        self.assertTrue(match["recorded"]["problems"])
        detail = self.client.get(f"{self.base}/progress", params=dict(table="returns")).json()
        self.assertTrue(next(c for c in detail["columns"] if c["column"] == "refund_amount")["problems"])

        # A fresh decision, made against the new metadata, clears the warning.
        self.decide(target_table="returns", target_column="refund_amount", decision="no_source")
        self.assertEqual([x["target_column"] for x in self.client.get(f"{self.base}/stale").json()], ["review_text"])

    def test_excel_sheets_and_import_round_trip(self):
        hit = self.refund_source()
        self.decide(target_table="returns", target_column="refund_amount", source_table=hit["table_id"],
                    source_column="RFND_AMT", decision="approved", mapping_type="transformed",
                    transformation="=HYPERLINK(\"http://example.invalid\")")
        table_id = self.client.get(f"{self.base}/progress", params=dict(table="returns")).json()["table"]["id"]

        sheet = self.client.get(f"{self.base}/map-table.xlsx", params=dict(table=table_id))
        self.assertEqual(sheet.status_code, 200, sheet.text)
        book = load_workbook(io.BytesIO(sheet.content))
        self.assertEqual(book.sheetnames, ["returns", "How to review"])
        ws = book["returns"]
        header = [c.value for c in ws[1]]
        self.assertEqual(ws.freeze_panes, "C2")
        self.assertEqual({rule.formula1.split(",")[0] for rule in ws.data_validations.dataValidation},
                         {'"Mapped', '"direct'})
        rows = [dict(zip(header, (c.value for c in r))) for r in ws.iter_rows(min_row=2)]
        refund = next(r for r in rows if r["target_column"] == "refund_amount")
        self.assertEqual(refund["reviewer_status"], "Mapped")
        cell = ws.cell(rows.index(refund) + 2, header.index("transformation") + 1)
        self.assertEqual((cell.data_type, cell.value), ("s", "=HYPERLINK(\"http://example.invalid\")"))

        # Fill in one open row, save with the instructions tab active, and import it back.
        todo = next(i for i, r in enumerate(rows) if r["reviewer_status"] == "To do")
        ws.cell(todo + 2, header.index("reviewer_status") + 1, "No source")
        book.active = book.sheetnames.index("How to review")
        buffer = io.BytesIO()
        book.save(buffer)
        result = self.client.post(f"{self.base}/decisions/import", files=dict(file=("reviewed.xlsx", buffer.getvalue())))
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual((result.json()["saved"], result.json()["error_count"]), (1, 0))

        approved = load_workbook(io.BytesIO(self.client.get(f"{self.base}/approved.xlsx").content))
        self.assertEqual(approved.sheetnames, ["Summary", "returns"])
        summary = [[c.value for c in r] for r in approved["Summary"].iter_rows()]
        returns = next(r for r in summary if r[0].endswith("returns"))
        self.assertEqual(returns[summary[0].index("mapped")], 1)
        self.assertEqual(returns[summary[0].index("no_source")], 1)
        self.assertEqual(approved["returns"].max_row, 3)  # header + two decided fields

    def test_bulk_export_as_excel(self):
        with (SAMPLE / "bulk_fields.csv").open("rb") as handle:
            run = self.client.post(f"{self.base}/bulk", files=dict(file=("fields.csv", handle.read()))).json()
        book = load_workbook(io.BytesIO(self.client.get(f"{self.base}/exports/{run['export']}.xlsx").content))
        ws = book.worksheets[0]
        self.assertEqual(ws.max_row, len(run["rows"]) + 1)
        self.assertEqual(self.client.get(f"{self.base}/exports/{run['export']}.pdf").status_code, 404)


if __name__ == "__main__":
    unittest.main()
