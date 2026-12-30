"""Project backups: a full round trip, what stays out, who may use them, and files that were tampered with."""
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from schema_compass import backup
from schema_compass.api import create_app
from schema_compass.feedback import FeedbackStore
from schema_compass.quality import check_exprs
from schema_compass.security import AuthConfig, RateLimiter
from schema_compass.workspace import Workspace
from tests.test_notify import SLACK, FakeNotifier

ROOT = Path(__file__).resolve().parents[1]
CSRF = {"X-Schema-Compass": "1"}
RETURNS, SOURCE = "lumen.sales.returns", "SRC_DW.SALES.RTN_TXN"
FIELDS = dict(return_id="RTN_ID", order_id="ORD_NBR", product_id="SKU_ID", return_quantity="RTN_QTY",
              return_reason="RTN_RSN_CD", refund_amount="RFND_AMT", return_date="RTN_DT")


def rezip(data: bytes, **changes) -> bytes:
    """The backup with some files replaced: name=bytes, a function of the old bytes, or None to leave it out."""
    changes = {k.replace("__", "/").replace("_dot_", "."): v for k, v in changes.items()}
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        files = {n: archive.read(n) for n in archive.namelist()}
    for name, new in changes.items():
        files[name] = new(files.get(name)) if callable(new) else new
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            if content is not None:
                archive.writestr(name, content)
    return out.getvalue()


def editing(change):
    def edit(raw):
        data = json.loads(raw)
        change(data)
        return json.dumps(data).encode()
    return edit


class BackupCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Workspace(Path(self.tmp.name) / "a")
        self.project = self.ws.seed_demo(ROOT / "samples")
        self.base = f"/api/projects/{self.project.id}"
        self.client = self.app(self.ws)

    def tearDown(self):
        self.tmp.cleanup()

    def app(self, workspace, auth=None):
        return TestClient(create_app(workspace, auth=auth, notifier=FakeNotifier(), limiter=RateLimiter()), headers=CSRF)

    def ok(self, response):
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def work(self):
        """A bit of everything a team records."""
        c, b = self.client, self.base
        for target, source in FIELDS.items():
            self.ok(c.post(f"{b}/feedback", json=dict(target_table=RETURNS, target_column=target, source_table=SOURCE,
                                                      source_column=source, decision="approved", reviewer="Ana", confidence=91.5)))
        self.ok(c.put(f"{b}/value-map", json=dict(target_table=RETURNS, target_column="return_reason", author="Ana",
                                                 entries=[dict(source="DMG", target="Damaged")], default_kind="value", default_value="Other")))
        self.ok(c.put(f"{b}/quality-rules", json=dict(target_table=RETURNS, target_column="return_date", min="2016-01-01",
                                                     required=True, author="Ana")))
        self.ok(c.put(f"{b}/quality-rules", json=dict(target_table=RETURNS, target_column="product_id", max_length=20, author="Ana")))
        self.ok(c.put(f"{b}/table-rules", json=dict(target_table=RETURNS, driving_table=SOURCE, driving_alias="r", author="Ravi",
                                                   joins=[dict(table="SRC_DW.SALES.ORD_HDR", alias="o", type="inner", on="o.ORD_NBR = r.ORD_NBR")],
                                                   key_columns=["return_id"], dedup_order="r.UPD_TS DESC")))
        self.ok(c.post(f"{b}/assign", json=dict(target_table="lumen.sales.orders", target_column="order_status", assignee="Ravi", by="Ana")))
        self.ok(c.post(f"{b}/comments", json=dict(target_table="lumen.sales.orders", target_column="order_status", author="Ana", body="Which one?")))
        self.ok(c.post(f"{b}/signoffs", json=dict(target_table=RETURNS, by="Mei", note="Agreed")))
        self.ok(c.post(f"{b}/profiles/source", files=dict(file=("p.csv", "table_name,column_name,row_count,null_pct,sample_values\nRTN_TXN,RTN_RSN_CD,10,0,DMG|WRG\n"))))
        FeedbackStore(self.project.root / "feedback.db").save_check_run(target_table=f"DATABRICKS:{RETURNS}", run_by="Ana", result=dict(
            rows=10, results=[dict(column="return_id", rule="missing", label="Required, but empty", failing=2)], failed=1, passed=False,
            fingerprint="abc", sql="SELECT 1"))
        self.ok(c.put(f"{b}/notifications", json=dict(webhook=SLACK)))

    def download(self, client=None, **kw):
        r = (client or self.client).get(f"{self.base}/backup.zip", **kw)
        self.assertEqual(r.status_code, 200, r.text)
        return r.content

    def restore(self, data, client=None, **kw):
        return (client or self.client).post("/api/backups/restore", files=dict(file=("b.zip", data)), **kw)

    def log(self, project):
        """The decision log with its stored JSON parsed, so key order doesn't matter."""
        read = lambda k, v: json.loads(v) if k in ("rules", "value_map", "snapshot", "result") else v
        return {t: [{k: read(k, v) for k, v in row.items()} for row in rows]
                for t, rows in backup._dump_decisions(project.root / "feedback.db").items()}


class RoundTripTests(BackupCase):
    def test_everything_arrives_on_another_server(self):
        self.work()
        data = self.download()
        other = Workspace(Path(self.tmp.name) / "b")
        client = self.app(other)
        info = self.ok(self.restore(data, client))
        there = other.get(info["id"])
        self.assertNotEqual(info["id"], self.project.id)
        self.assertEqual(self.log(there), self.log(self.project))
        for side in ("source", "target"):
            self.assertEqual(there.path(side).read_bytes(), self.project.path(side).read_bytes())
            self.assertEqual(there.meta[f"{side}_report"], self.project.meta[f"{side}_report"])
        self.assertEqual(there.profiles("source"), self.project.profiles("source"))
        self.assertEqual({p.name: p.read_bytes() for p in there.knowledge_dir.iterdir()},
                         {p.name: p.read_bytes() for p in self.project.knowledge_dir.iterdir()})
        self.assertEqual(there.audit_log()[0]["action"], "project_restored_from_backup")
        self.assertEqual(there.audit_log()[1:], self.project.audit_log()[1:])  # the download itself came after
        here, new = self.base, f"/api/projects/{info['id']}"
        for path in (f"/signoffs?table={RETURNS}", f"/checks?table={RETURNS}", f"/table-rules?table={RETURNS}",
                     f"/load-sql?table={RETURNS}", "/progress", "/assigned"):
            a, b = self.client.get(here + path), client.get(new + path)
            self.assertEqual((a.status_code, b.status_code), (200, 200), path)
            read = lambda r: r.json() if "json" in r.headers["content-type"] else r.text
            self.assertEqual(read(b), read(a), path)
        self.assertEqual([p.name for p in other.home.iterdir()], ["projects"])

    def test_webhook_and_members_stay_out(self):
        self.work()
        self.project.meta["members"] = {"lee@example.com": "owner"}
        data = self.download()
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            text = b"".join(archive.read(n) for n in archive.namelist())
        self.assertNotIn(SLACK.encode(), text)
        self.assertNotIn(b"lee@example.com", text)
        self.assertNotIn("notify", self.ws.get(self.ok(self.restore(data))["id"]).meta)

    def test_an_empty_project(self):
        p = self.ws.create("Just started")
        info = self.ok(self.restore(backup.create(p)))
        self.assertEqual((info["name"], info["ready"]), ("Just started", False))

    def test_every_file_reaches_durable_storage_project_last(self):
        pushed = []
        other = Workspace(Path(self.tmp.name) / "c", sync=lambda path, deleted=False: pushed.append(path.name))
        backup.restore(other, self.download())
        self.assertIn("source_metadata.csv", pushed)
        self.assertEqual((pushed[-1], pushed.count("project.json")), ("project.json", 1))

        def full(path, deleted=False):
            raise OSError("volume is full")
        other.sync = full
        with self.assertRaises(OSError):
            backup.restore(other, self.download())
        self.assertEqual(len(other.projects()), 1)


class TamperedTests(BackupCase):
    def refused(self, data, text):
        before = sorted(p.name for p in (self.ws.home / "projects").iterdir())
        r = self.restore(data)
        self.assertEqual(r.status_code, 400, r.text)
        self.assertIn(text, r.json()["detail"])
        self.assertEqual(sorted(p.name for p in (self.ws.home / "projects").iterdir()), before)
        self.assertEqual([p.name for p in self.ws.home.iterdir()], ["projects"])

    def test_other_files(self):
        out = io.BytesIO()
        zipfile.ZipFile(out, "w").close()
        self.refused(b"not a zip", "isn't a zip file")
        self.refused(out.getvalue(), "isn't a Schema Compass backup")
        data = self.download()
        self.refused(data[:len(data) // 2], "isn't a zip file")
        self.refused(rezip(data, backup_dot_json=editing(lambda m: m.update(format=99, app_version="9.0"))), "newer version")

    def test_damaged_contents(self):
        self.work()
        data = self.download()
        change = lambda table, **new: rezip(data, decisions_dot_json=editing(lambda d: d[table][0].update(new)))
        bad_rules = lambda **new: json.dumps(dict(dict(driving_table="T", driving_alias="r", joins=[]), **new))
        for bad in (change("decisions", decision="maybe"), change("decisions", reviewer=None), change("decisions", id="1; DROP"),
                    change("decisions", created_at="<b>now</b>"), change("quality_rules", rules='{"max_length": "1) OR (1=1"}'),
                    change("quality_rules", rules="[]"), change("quality_rules", rules="{"), change("signoffs", snapshot='{"fields": 3}'),
                    change("table_rules", rules=bad_rules(driving_alias="r; DROP")),
                    change("table_rules", rules=bad_rules(joins=[dict(table="A", alias="a", type="cross", on="1=1")])),
                    change("check_runs", result='{"rows": "<img>"}'), rezip(data, audit_dot_log=b'{"at": 1}\n'),
                    rezip(data, source_profile_dot_json=b'{"T|c": {"row_count": "many"}}'),
                    rezip(data, decisions_dot_json=lambda raw: raw[:-5]), rezip(data, decisions_dot_json=b"[" * 200_000),
                    rezip(data, backup_dot_json=editing(lambda m: m["project"].update(name=None)))):
            self.refused(bad, "damaged or was changed by hand")
        self.refused(rezip(data, source_metadata_dot_csv=b"a,b\n1,2\n"), "Could not find a column")

    def test_names_cannot_leave_the_project_folder(self):
        data = rezip(self.download(), **{"../../evil.txt": b"x", "knowledge/../../evil.md": b"x", "feedback_dot_db": b"x"})
        info = self.ok(self.restore(data))
        self.assertFalse(list(Path(self.tmp.name).rglob("evil*")))
        self.assertFalse((self.ws.get(info["id"]).root / "feedback.db").exists() and
                         (self.ws.get(info["id"]).root / "feedback.db").read_bytes() == b"x")

    def test_too_large_when_unpacked(self):
        data, limit = self.download(), backup.MAX_UNPACKED
        backup.MAX_UNPACKED = 1000
        try:
            self.refused(data, "too large")
            self.assertEqual(self.client.get(f"{self.base}/backup.zip").status_code, 413)
        finally:
            backup.MAX_UNPACKED = limit

    def test_a_date_rule_cannot_end_its_quote(self):
        rules = dict(min="2020-01-01' OR '1'='1")
        self.assertIn("< DATE '2020-01-01\\' OR \\'1\\'=\\'1'", str(check_exprs("d", rules, "DATE", "DATABRICKS")[0][1]))
        self.assertIn("< TIMESTAMP '2020-01-01'' OR ''1''=''1'", check_exprs("d", rules, "TIMESTAMP", "SNOWFLAKE")[0][1])


class AccessTests(BackupCase):
    def setUp(self):
        super().setUp()
        self.project.meta["members"] = {"ana@example.com": "owner", "mei@example.com": "reviewer"}
        self.client = self.app(self.ws, AuthConfig(mode="proxy", admins={"admin@example.com"}))
        self.ana, self.mei, self.lee = ({"X-Forwarded-Email": f"{n}@example.com"} for n in ("ana", "mei", "lee"))

    def test_only_owners_download(self):
        self.assertEqual(self.client.get(f"{self.base}/backup.zip", headers=self.mei).status_code, 403)
        self.assertEqual(self.client.get(f"{self.base}/backup.zip", headers=self.lee).status_code, 404)
        info = self.ok(self.restore(self.download(headers=self.ana), headers=self.lee))
        self.assertEqual((info["my_role"], info["members"], info["visibility"]), ("owner", {"lee@example.com": "owner"}, "members"))
        self.assertEqual(self.client.get(f"/api/projects/{info['id']}", headers=self.mei).status_code, 404)

    def test_only_people_who_can_create_projects_restore(self):
        data = self.download(headers=self.ana)
        strict = self.app(self.ws, AuthConfig(mode="proxy", admins={"admin@example.com"}, creators="admins"))
        self.assertEqual(self.restore(data, strict, headers=self.ana).status_code, 403)

    def test_bring_back_a_deleted_project(self):
        self.ok(self.client.delete(self.base, headers=self.ana))
        self.assertEqual(self.client.get(self.base, headers=self.ana).status_code, 404)
        for who, code in ((self.mei, 403), (self.lee, 404)):
            self.assertEqual(self.ok(self.client.get("/api/deleted-projects", headers=who)), [])
            self.assertEqual(self.client.post(f"/api/deleted-projects/{self.project.id}/restore", headers=who).status_code, code)
        client = self.app(Workspace(self.ws.home), AuthConfig(mode="proxy"))  # after a restart too
        listed = self.ok(client.get("/api/deleted-projects", headers=self.ana))
        self.assertEqual([(d["id"], d["deleted_by"]) for d in listed], [(self.project.id, "ana@example.com")])
        info = self.ok(client.post(f"/api/deleted-projects/{self.project.id}/restore", headers=self.ana))
        self.assertNotIn("deleted_at", info)
        self.assertEqual(client.get(self.base, headers=self.mei).status_code, 200)
        self.assertEqual(client.post(f"/api/deleted-projects/{self.project.id}/restore", headers=self.ana).status_code, 404)


if __name__ == "__main__":
    unittest.main()
