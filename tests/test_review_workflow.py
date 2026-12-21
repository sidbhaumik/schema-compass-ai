import csv
import io
import sqlite3
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from schema_compass.api import create_app
from schema_compass.feedback import FeedbackStore
from schema_compass.workspace import Workspace

ROOT = Path(__file__).resolve().parents[1]
CSRF = {"X-Schema-Compass": "1"}
OLD_SCHEMA = """
CREATE TABLE decisions (
    id INTEGER PRIMARY KEY,
    target_table TEXT NOT NULL, target_column TEXT NOT NULL DEFAULT '',
    source_table TEXT NOT NULL, source_column TEXT NOT NULL DEFAULT '',
    decision TEXT NOT NULL CHECK (decision IN ('approved', 'rejected', 'needs_research')),
    confidence REAL, reviewer TEXT NOT NULL, note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX decisions_pair ON decisions(target_table, target_column, source_table, source_column, id);
"""


class StoreTests(unittest.TestCase):
    def test_old_decision_log_is_migrated(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fb.db"
            with sqlite3.connect(path) as db:
                db.executescript(OLD_SCHEMA)
                db.execute("INSERT INTO decisions(target_table, target_column, source_table, source_column, decision, "
                           "reviewer) VALUES ('T:t', 'c', 'S:s', 'x', 'approved', 'qa')")
            db.close()
            store = FeedbackStore(path)
            self.assertEqual(store.history()[0]["source_column"], "x")
            store.record(target_table="T:t", target_column="d", decision="no_source", reviewer="qa",
                         mapping_type="constant", transformation="'USD'")
            statuses = store.field_statuses()
            self.assertEqual(statuses[("T:t", "c")]["status"], "mapped")
            self.assertEqual(statuses[("T:t", "d")]["transformation"], "'USD'")

    def test_status_follows_latest_non_rejected_decision(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = FeedbackStore(Path(tmp) / "fb.db")
            rec = lambda **kw: store.record(target_table="T:t", target_column="c", reviewer="qa", **kw)
            rec(source_table="S:s", source_column="a", decision="approved")
            self.assertEqual(store.field_statuses()[("T:t", "c")]["source_column"], "a")
            rec(source_table="S:s", source_column="a", decision="rejected")
            self.assertNotIn(("T:t", "c"), store.field_statuses())  # back to "to do"
            rec(decision="no_source")
            rec(source_table="S:s", source_column="b", decision="approved", mapping_type="combined",
                extra_sources=["s.c"], transformation="a || b")
            current = store.field_statuses()[("T:t", "c")]
            self.assertEqual((current["status"], current["source_column"], current["extra_sources"]),
                             ("mapped", "b", "s.c"))
            for bad in (dict(decision="no_source", source_table="S:s"), dict(decision="approved"),
                        dict(decision="approved", source_table="S:s", mapping_type="constant"),
                        dict(decision="rejected", source_table="S:s", extra_sources=["s.c"])):
                with self.assertRaises(ValueError, msg=bad):
                    rec(**bad)
            out = Path(tmp) / "s2t.csv"
            self.assertEqual(store.export_s2t(out), 1)
            with out.open() as handle:
                row = next(csv.DictReader(handle))
            self.assertEqual((row["target_table"], row["source_table"], row["additional_sources"]), ("t", "s", "s.c"))


class ReviewApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        ws = Workspace(self.tmp.name)
        self.project = ws.seed_demo(ROOT / "samples")
        self.client = TestClient(create_app(ws), headers=CSRF)
        self.base = f"/api/projects/{self.project.id}"

    def tearDown(self):
        self.tmp.cleanup()

    def decide(self, **body):
        return self.client.post(f"{self.base}/feedback", json=dict(reviewer="qa", **body))

    def test_manual_source_no_source_and_validation(self):
        hits = self.client.get(f"{self.base}/sources", params=dict(q="rfnd")).json()
        self.assertTrue(any(h["column"] == "RFND_AMT" for h in hits))
        hit = next(h for h in hits if h["column"] == "RFND_AMT")
        ok = self.decide(target_table="returns", target_column="refund_amount", source_table=hit["table_id"],
                         source_column="RFND_AMT", decision="approved", mapping_type="transformed",
                         transformation="CAST(RFND_AMT AS DECIMAL(18,2))")
        self.assertEqual(ok.status_code, 200, ok.text)
        match = self.client.post(f"{self.base}/match", json=dict(table="returns", column="refund_amount")).json()
        self.assertEqual(match["recorded"]["status"], "mapped")
        self.assertIn("CAST", match["recorded"]["transformation"])
        self.assertEqual(self.decide(target_table="returns", target_column="refund_amount", source_table="NOPE",
                                     source_column="X", decision="approved").status_code, 400)
        self.assertEqual(self.decide(target_table="returns", target_column="refund_amount",
                                     source_table=hit["table"], source_column="NOT_A_COLUMN",
                                     decision="approved").status_code, 400)
        self.assertEqual(self.decide(target_table="returns", target_column="nope", decision="no_source").status_code, 400)
        self.assertEqual(self.decide(target_table="returns", target_column="refund_amount", source_table=hit["table"],
                                     source_column="RFND_AMT", decision="approved",
                                     extra_sources=["not-a-ref"]).status_code, 400)
        none = self.decide(target_table="customer_reviews", target_column="review_text", decision="no_source",
                           mapping_type="not_populated")
        self.assertEqual(none.status_code, 200, none.text)

    def test_import_errors_name_the_field_not_the_exception(self):
        rows = [dict(target_table="x" * 600, target_column="refund_amount", reviewer_status="No source")]
        buffer = io.StringIO()
        writer = csv.DictWriter(buffer, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
        result = self.client.post(f"{self.base}/decisions/import",
                                  files=dict(file=("reviewed.csv", buffer.getvalue()))).json()
        self.assertEqual((result["saved"], result["error_count"]), (0, 1))
        message = result["errors"][0]["error"]
        self.assertEqual(message, "Check target_table: a value is missing, too long or not allowed.")
        self.assertNotIn("validation error", message.lower())
        self.assertNotIn("pydantic", message.lower())

    def test_progress_batch_import_and_sheets(self):
        tables = self.client.get(f"{self.base}/progress").json()
        returns = next(t for t in tables if t["table"].endswith("returns"))
        self.assertEqual(returns["done"], 0)
        mapped = self.client.post(f"{self.base}/map-table", json=dict(table="returns")).json()
        use = [c for c in mapped["columns"] if c["advice"]["decision"] == "use"]
        batch = [dict(target_table="returns", target_column=c["target"]["column"]["name"],
                      source_table=c["candidates"][0]["source_table"]["name"],
                      source_column=c["candidates"][0]["source_column"]["name"], decision="approved", reviewer="qa")
                 for c in use]
        bad = batch + [dict(target_table="returns", target_column="nope", decision="no_source", reviewer="qa")]
        self.assertEqual(self.client.post(f"{self.base}/feedback/batch", json=dict(decisions=bad)).status_code, 400)
        self.assertEqual(self.client.get(f"{self.base}/progress").json(), tables)  # nothing saved
        self.assertEqual(self.client.post(f"{self.base}/feedback/batch", json=dict(decisions=batch)).json()["saved"],
                         len(batch))
        detail = self.client.get(f"{self.base}/progress", params=dict(table="returns")).json()
        self.assertEqual(sum(c["status"] == "mapped" for c in detail["columns"]), len(batch))

        sheet = self.client.get(f"{self.base}/map-table.csv", params=dict(table=detail["table"]["id"])).text
        rows = list(csv.DictReader(io.StringIO(sheet)))
        self.assertEqual(sum(r["reviewer_status"] == "Mapped" for r in rows), len(batch))
        todo = [r for r in rows if r["reviewer_status"] == "To do"]
        self.assertTrue(todo)
        todo[0]["reviewer_status"] = "No source"
        todo[0]["transformation"] = "NULL"
        if len(todo) > 1:
            todo[1]["reviewer_status"] = "maybe?"
        buffer = io.StringIO()
        writer = csv.DictWriter(buffer, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
        result = self.client.post(f"{self.base}/decisions/import",
                                  files=dict(file=("reviewed.csv", buffer.getvalue()))).json()
        self.assertEqual(result["saved"], 1)  # the already-mapped rows are unchanged, so not repeated
        self.assertEqual(result["error_count"], 1 if len(todo) > 1 else 0)
        again = self.client.post(f"{self.base}/decisions/import", files=dict(file=("reviewed.csv", buffer.getvalue())))
        self.assertEqual(again.json()["saved"], 0)
        done = next(t for t in self.client.get(f"{self.base}/progress").json() if t["table"].endswith("returns"))
        self.assertEqual((done["mapped"], done["no_source"]), (len(batch), 1))
        approved = list(csv.DictReader(io.StringIO(self.client.get(f"{self.base}/approved.csv").text)))
        self.assertEqual(len(approved), len(batch) + 1)
        self.assertIn("NULL", [r["transformation"] for r in approved])
        self.assertFalse(any(":" in r["target_table"] for r in approved))  # names, so it can be re-ingested


if __name__ == "__main__":
    unittest.main()
