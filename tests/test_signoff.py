"""Signing off a table freezes a numbered version; later changes show against it."""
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
from schema_compass.security import AuthConfig
from schema_compass.signoff import compare, describe
from schema_compass.workspace import Workspace

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "samples" / "retail-acquisition"
CSRF = {"X-Schema-Compass": "1"}
TABLE = "customer_reviews"
COLUMNS = ["review_id", "product_id", "rating", "review_text"]


def field(column, **kw):
    return dict(dict(column=column, data_type="STRING", status="no_source", source_table="", source_column="",
                     mapping_type="", transformation="", extra_sources=[], reviewer="qa", note="", decided_at="",
                     decision_id=1), **kw)


class CompareTests(unittest.TestCase):
    def test_changes_are_found_and_described(self):
        old = dict(fields=[field("a"), field("b"), field("gone")], rules=None)
        new = dict(fields=[field("a", reviewer="someone else", note="re-approved"),  # same mapping: no change
                           field("b", status="mapped", source_table="S.T", source_column="X", mapping_type="direct"),
                           field("new")], rules=dict(driving_table="S.T"))
        diff = compare(old, new)
        self.assertTrue(diff["changed"] and diff["rules_changed"])
        changes = {c["column"]: c for c in diff["fields"]}
        self.assertEqual(set(changes), {"b", "new", "gone"})
        self.assertEqual(changes["b"]["what"], ["status", "source", "mapping type"])
        self.assertEqual(describe(changes["b"]), "b: status no source → mapped; source none → S.T.X; mapping type none → direct.")
        self.assertIn("no longer in", describe(changes["gone"]))
        self.assertFalse(compare(old, old)["changed"])

    def test_types_written_differently_are_the_same(self):
        version = lambda data_type: dict(fields=[field("a", data_type=data_type)], rules=None)
        self.assertFalse(compare(version("DECIMAL(12, 2)"), version("decimal(12,2)"))["changed"])
        self.assertEqual(compare(version("DECIMAL(12,2)"), version("decimal(14,2)"))["fields"][0]["what"], ["target type"])


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Workspace(self.tmp.name)
        self.project = self.ws.seed_demo(ROOT / "samples")
        self.client = TestClient(create_app(self.ws), headers=CSRF)
        self.base = f"/api/projects/{self.project.id}"

    def tearDown(self):
        self.tmp.cleanup()

    def decide(self, client=None, **body):
        response = (client or self.client).post(f"{self.base}/feedback", json=dict(reviewer="qa", target_table=TABLE, **body))
        self.assertEqual(response.status_code, 200, response.text)

    def settle(self):
        for column in COLUMNS:
            self.decide(target_column=column, decision="no_source", mapping_type="not_populated")

    def sign(self, client=None, **body):
        return (client or self.client).post(f"{self.base}/signoffs", json=dict(dict(target_table=TABLE, by="ana"), **body))

    def view(self):
        return self.client.get(f"{self.base}/signoffs", params=dict(table=TABLE)).json()

    def test_sign_off_needs_every_field_settled(self):
        blocked = self.sign()
        self.assertEqual(blocked.status_code, 400)
        self.assertIn("4 fields are still open", blocked.json()["detail"])
        self.assertEqual(self.view()["readiness"]["open"], COLUMNS)
        self.settle()
        self.assertTrue(self.view()["readiness"]["ready"])
        self.assertEqual(self.sign(by="").status_code, 400)  # a name, in single-user mode

    def test_versions_changes_and_exports(self):
        self.settle()
        first = self.sign(note="Agreed in the mapping review").json()
        self.assertEqual((first["state"]["version"], first["state"]["changed"]), (1, False))
        self.assertIn("Nothing changed since version 1", self.sign().json()["detail"])

        self.decide(target_column="product_id", source_table="ITEM_MSTR", source_column="SKU_ID", decision="approved",
                    mapping_type="direct")
        state = self.view()["state"]
        self.assertTrue(state["changed"])
        self.assertEqual(state["changed_fields"], ["product_id"])
        self.assertIn("product_id: status no source → mapped", state["changes"][0])
        progress = {t["table"].split(".")[-1]: t["signoff"] for t in self.client.get(f"{self.base}/progress").json()}
        self.assertEqual((progress[TABLE]["version"], progress[TABLE]["changed"]), (1, True))
        self.assertEqual(progress["returns"]["version"], 0)

        rules = dict(target_table=TABLE, driving_table="ITEM_MSTR", author="ana")
        self.assertEqual(self.client.put(f"{self.base}/table-rules", json=rules).status_code, 200)
        self.assertIn("The table rules changed.", self.view()["state"]["changes"])

        second = self.sign().json()
        self.assertEqual([v["version"] for v in second["versions"]], [2, 1])
        self.assertFalse(second["state"]["changed"])
        between = self.client.get(f"{self.base}/signoffs/compare", params=dict(table=TABLE, version=1, to=2)).json()
        self.assertEqual(([f["column"] for f in between["fields"]], between["rules_changed"]), (["product_id"], True))
        self.assertEqual(self.client.get(f"{self.base}/signoffs/compare", params=dict(table="returns")).status_code, 404)

        # Version 1 stays as it was signed.
        book = load_workbook(io.BytesIO(self.client.get(f"{self.base}/signoffs/1.xlsx", params=dict(table=TABLE)).content))
        self.assertEqual(book.sheetnames, ["Sign-off", TABLE])
        info = {r[0].value: r[1].value for r in book["Sign-off"].iter_rows(min_row=2)}
        self.assertEqual((info["Version"], info["Note"], info["Mapped"]), (1, "Agreed in the mapping review", 0))
        header = [c.value for c in book[TABLE][1]]
        frozen = {r[0].value: dict(zip(header, (c.value for c in r))) for r in book[TABLE].iter_rows(min_row=2)}
        self.assertEqual(frozen["product_id"]["status"], "no source")
        self.assertEqual(self.client.get(f"{self.base}/signoffs/9.xlsx", params=dict(table=TABLE)).status_code, 404)

        summary = load_workbook(io.BytesIO(self.client.get(f"{self.base}/approved.xlsx").content))["Summary"]
        header = [c.value for c in summary[1]]
        row = next(dict(zip(header, (c.value for c in r))) for r in summary.iter_rows(min_row=2)
                   if r[0].value.endswith(TABLE))
        self.assertEqual((row["signed_off_version"], row["changed_since_sign_off"]), (2, "no"))
        self.assertIn("table_signed_off", {a["action"] for a in self.client.get(f"{self.base}/audit").json()})

    def test_stale_decisions_block_sign_off(self):
        self.settle()
        with (SAMPLE / "target_metadata.csv").open(newline="", encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
        for row in rows:
            if row["COLUMN_PHYSICAL_NAME"] == "rating":
                row["COLUMN_DATATYPE"] = "DECIMAL(3,1)"
        out = io.StringIO()
        writer = csv.DictWriter(out, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
        up = self.client.post(f"{self.base}/metadata/target", files=dict(file=("target.csv", out.getvalue().encode())),
                              data=dict(platform="DATABRICKS"))
        self.assertEqual(up.status_code, 200, up.text)
        self.assertEqual(self.view()["readiness"]["stale"], ["rating"])
        self.assertIn("Recheck rating first", self.sign().json()["detail"])

    def test_only_owners_sign_off(self):
        auth = AuthConfig(mode="proxy", admins={"ana@example.com"})
        admin = TestClient(create_app(self.ws, auth=auth), headers=dict(CSRF, **{"X-Forwarded-Email": "ana@example.com"}))
        self.assertEqual(admin.post(f"{self.base}/members", json=dict(email="bo@example.com", role="reviewer")).status_code, 200)
        reviewer = TestClient(create_app(self.ws, auth=auth), headers=dict(CSRF, **{"X-Forwarded-Email": "bo@example.com"}))
        for column in COLUMNS:
            self.decide(client=reviewer, target_column=column, decision="no_source")
        self.assertEqual(self.sign(client=reviewer).status_code, 403)
        self.assertFalse(reviewer.get(f"{self.base}/signoffs", params=dict(table=TABLE)).json()["can_sign"])
        signed = self.sign(client=admin, by="someone else").json()
        self.assertEqual(signed["versions"][0]["signed_by"], "ana@example.com")


class MigrationTests(unittest.TestCase):
    def test_existing_decision_log_gets_the_signoff_table(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fb.db"
            FeedbackStore(path)
            with sqlite3.connect(path) as db:
                db.execute("DROP TABLE signoffs")
            db.close()
            store = FeedbackStore(path)
            store.sign_off(target_table="T:t", snapshot=dict(fields=[]), signed_by="a")
            again = store.sign_off(target_table="T:t", snapshot=dict(fields=[]), signed_by="a")
            self.assertEqual(again["version"], 2)
            self.assertEqual(store.signoff("T:t", 1)["version"], 1)


if __name__ == "__main__":
    unittest.main()
