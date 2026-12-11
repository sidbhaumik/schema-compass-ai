import io
import re
import tempfile
import unittest
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from schema_compass.api import create_app
from schema_compass.export import safe_cell, to_csv
from schema_compass.security import AuthConfig, RateLimiter
from schema_compass.workspace import Workspace, read_table_file

SAMPLES = Path(__file__).resolve().parents[1] / "samples"
CSRF = {"X-Schema-Compass": "1"}


def as_user(email):
    return {**CSRF, "X-Forwarded-Email": email}


class ProxyModeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        auth = AuthConfig(mode="proxy", admins={"admin@example.com"})
        self.client = TestClient(create_app(Workspace(self.tmp.name), auth=auth, samples_dir=SAMPLES))
        r = self.client.post("/api/samples/retail-acquisition/projects", headers=as_user("owner@example.com"))
        self.assertEqual(r.status_code, 200)
        self.pid = r.json()["id"]
        self.base = f"/api/projects/{self.pid}"

    def tearDown(self):
        self.tmp.cleanup()

    def test_requests_without_identity_are_rejected(self):
        self.assertEqual(self.client.get("/api/projects", headers=CSRF).status_code, 401)
        self.assertEqual(self.client.get("/api/config").status_code, 401)
        self.assertEqual(self.client.get("/healthz").status_code, 200)  # health check stays open

    def test_private_project_is_hidden_from_non_members(self):
        stranger = as_user("stranger@example.com")
        self.assertEqual(self.client.get("/api/projects", headers=stranger).json(), [])
        self.assertEqual(self.client.get(self.base, headers=stranger).status_code, 404)
        self.assertEqual(self.client.delete(self.base, headers=stranger).status_code, 404)
        self.assertEqual(self.client.get(self.base, headers=as_user("admin@example.com")).json()["my_role"], "owner")

    def test_roles_limit_actions(self):
        owner = as_user("owner@example.com")
        for email, role in (("viewer@example.com", "viewer"), ("rev@example.com", "reviewer")):
            self.assertEqual(self.client.post(f"{self.base}/members", headers=owner,
                                              json=dict(email=email, role=role)).status_code, 200)
        viewer, reviewer = as_user("viewer@example.com"), as_user("rev@example.com")
        match = self.client.post(f"{self.base}/match", headers=viewer, json=dict(table="returns", column="refund_amount"))
        self.assertEqual(match.status_code, 200)
        top = match.json()["candidates"][0]
        decision = dict(target_table=match.json()["target"]["table"]["id"], target_column="refund_amount",
                        source_table=top["source_table"]["id"], source_column="RFND_AMT", decision="approved",
                        reviewer="someone-else")
        self.assertEqual(self.client.post(f"{self.base}/feedback", headers=viewer, json=decision).status_code, 403)
        self.assertEqual(self.client.post(f"{self.base}/feedback", headers=reviewer, json=decision).status_code, 200)
        # behind sign-in, the recorded reviewer is always the signed-in user
        self.assertEqual(self.client.get(f"{self.base}/feedback", headers=viewer).json()[0]["reviewer"], "rev@example.com")
        upload = dict(file=("t.csv", "table_name,column_name\nx.y.z,a\n"))
        self.assertEqual(self.client.post(f"{self.base}/metadata/target", headers=reviewer, files=upload).status_code, 403)
        self.assertEqual(self.client.delete(self.base, headers=reviewer).status_code, 403)
        self.assertEqual(self.client.post(f"{self.base}/members", headers=reviewer,
                                          json=dict(email="x@example.com", role="owner")).status_code, 403)
        # the last owner cannot be removed
        self.assertEqual(self.client.post(f"{self.base}/members", headers=owner,
                                          json=dict(email="owner@example.com", role=None)).status_code, 400)
        actions = [a["action"] for a in self.client.get(f"{self.base}/audit", headers=owner).json()]
        self.assertIn("decision_recorded", actions)
        self.assertIn("member_changed", actions)
        self.assertEqual(self.client.get(f"{self.base}/audit", headers=reviewer).status_code, 403)

    def test_visibility_everyone_grants_view_only(self):
        owner, other = as_user("owner@example.com"), as_user("other@example.com")
        self.client.post(f"{self.base}/visibility", headers=owner, json=dict(visibility="everyone"))
        self.assertEqual(self.client.get(self.base, headers=other).json()["my_role"], "viewer")
        self.assertNotIn("members", self.client.get(self.base, headers=other).json())

    def test_creators_can_be_restricted_to_admins(self):
        auth = AuthConfig(mode="proxy", admins={"admin@example.com"}, creators="admins")
        client = TestClient(create_app(Workspace(self.tmp.name + "/b"), auth=auth))
        self.assertEqual(client.post("/api/projects", headers=as_user("u@example.com"), json=dict(name="x")).status_code, 403)
        self.assertEqual(client.post("/api/projects", headers=as_user("admin@example.com"), json=dict(name="x")).status_code, 200)


class RequestProtectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app = create_app(Workspace(self.tmp.name), samples_dir=SAMPLES)

    def tearDown(self):
        self.tmp.cleanup()

    def test_state_changes_need_csrf_header(self):
        client = TestClient(self.app)
        self.assertEqual(client.post("/api/projects", json=dict(name="x")).status_code, 403)
        self.assertEqual(client.post("/api/projects", json=dict(name="x"), headers=CSRF).status_code, 200)

    def test_security_headers(self):
        response = TestClient(self.app).get("/")
        self.assertIn("script-src 'self'", response.headers["content-security-policy"])
        self.assertEqual(response.headers["x-frame-options"], "DENY")
        self.assertEqual(response.headers["x-content-type-options"], "nosniff")
        self.assertNotIn("<script>", response.text)  # all scripts are external, so CSP can forbid inline ones
        self.assertEqual(TestClient(self.app).get("/static/app.js").status_code, 200)

    def test_page_links_versioned_files(self):
        """After an upgrade, browsers fetch the new script and stylesheet instead of cached old ones."""
        response = TestClient(self.app).get("/")
        self.assertEqual(response.headers["cache-control"], "no-cache")
        found = re.findall(r'"/static/(app\.(?:js|css))\?v=([0-9a-f]{12})"', response.text)
        self.assertEqual(sorted(name for name, _ in found), ["app.css", "app.js"])
        self.assertEqual(TestClient(self.app).get(f"/static/app.js?v={found[0][1]}").status_code, 200)

    def test_rate_limits(self):
        app = create_app(Workspace(self.tmp.name + "/r"), limiter=RateLimiter({"write": (2, 3600)}))
        client = TestClient(app, headers=CSRF)
        codes = [client.post("/api/projects", json=dict(name=f"p{i}")).status_code for i in range(3)]
        self.assertEqual(codes, [200, 200, 429])

    def test_auth_mode_detection(self):
        self.assertEqual(AuthConfig.from_env({}).mode, "local")
        self.assertEqual(AuthConfig.from_env({"DATABRICKS_APP_PORT": "8000"}).mode, "proxy")
        with self.assertRaises(ValueError):
            AuthConfig.from_env({"SCHEMA_COMPASS_AUTH": "none"})


class EmailValidationTests(unittest.TestCase):
    def test_valid_and_invalid_addresses(self):
        from schema_compass.workspace import valid_email

        self.assertTrue(valid_email("a.b@example.co.uk"))
        for bad in ("", "no-at", "a@b", "a@@b.com", "a b@c.com", "@b.com", "a@.com", "a@b.", "x" * 300 + "@b.com"):
            self.assertFalse(valid_email(bad), bad)

    def test_hostile_input_is_fast(self):
        import time

        from schema_compass.workspace import valid_email

        start = time.perf_counter()
        valid_email("a@" + "a." * 50_000 + "!")
        self.assertLess(time.perf_counter() - start, 0.5)


class UploadHardeningTests(unittest.TestCase):
    def test_zip_bomb_and_fake_xlsx_rejected(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("xl/workbook.xml", "")
            archive.writestr("xl/worksheets/sheet1.xml", "0" * 50_000_000)
        with self.assertRaises(ValueError):
            read_table_file("bomb.xlsx", buffer.getvalue())
        with self.assertRaises(ValueError):
            read_table_file("fake.xlsx", b"not a zip file")

    def test_row_and_column_limits(self):
        wide = ",".join(f"c{i}" for i in range(500)) + "\n"
        with self.assertRaises(ValueError):
            read_table_file("wide.csv", wide.encode())

    def test_formula_injection_neutralized(self):
        self.assertEqual(safe_cell("=HYPERLINK(\"http://x\")"), "'=HYPERLINK(\"http://x\")")
        self.assertEqual(safe_cell("plain"), "plain")
        self.assertIn("'@SUM", to_csv([dict(target_table="@SUM(A1)")]))


if __name__ == "__main__":
    unittest.main()
