"""Notifications: webhook checks, message formats, and which events reach which people."""
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from schema_compass.api import create_app
from schema_compass.notify import (DEFAULT_HOSTS, Event, channel_kind, Notifier, SmtpConfig, check_webhook, settings_view,
                                   webhook_payload)
from schema_compass.security import AuthConfig
from schema_compass.workspace import Workspace

ROOT = Path(__file__).resolve().parents[1]
CSRF = {"X-Schema-Compass": "1"}
SLACK = "https://hooks.slack.com/services/T000/B000/secretpart1234"
SMTP = SmtpConfig(host="smtp.example.com", sender="compass@example.com")


class FakeNotifier(Notifier):
    """Delivers synchronously and records what would have been sent."""

    def __init__(self, smtp=SMTP, fail=False):
        super().__init__(smtp, hosts=list(DEFAULT_HOSTS), background=False)
        self.posts, self.mails, self.fail = [], [], fail

    def post_json(self, url, payload):
        if self.fail:
            raise RuntimeError("the channel answered 404")
        self.posts.append((url, payload))

    def send_mail(self, message):
        self.mails.append(message)


class UnitTests(unittest.TestCase):
    def test_check_webhook(self):
        hosts = list(DEFAULT_HOSTS)
        self.assertEqual(check_webhook(f" {SLACK} ", hosts), SLACK)
        self.assertTrue(check_webhook("https://acme.webhook.office.com/webhookb2/x", hosts))
        self.assertTrue(check_webhook("https://prod-12.westus.logic.azure.com:443/workflows/x", hosts))
        for url, message in [("http://hooks.slack.com/x", "https://"), ("https://hooks.slack.com:8443/x", "https://"),
                             ("https://user:pw@hooks.slack.com/x", "https://"), ("https://169.254.169.254/x", "isn't one"),
                             ("https://hooks.slack.com.evil.example/x", "isn't one"), ("not a url", "https://")]:
            with self.assertRaises(ValueError) as caught:
                check_webhook(url, hosts)
            self.assertIn(message, str(caught.exception))
        self.assertTrue(check_webhook("https://chat.internal.example:8065/hook", hosts + ["chat.internal.example"]))
        with self.assertRaises(ValueError):
            check_webhook("https://hooks.slack.com:abc/x", hosts)

    def test_settings_view_hides_the_url(self):
        view = settings_view(dict(notify=dict(webhook=SLACK, events=["comment"], email=False)))
        self.assertEqual((view["webhook_host"], view["webhook_hint"], view["events"], view["email"]),
                         ("hooks.slack.com", "…1234", ["comment"], False))
        self.assertNotIn(SLACK, str(view))
        self.assertEqual(settings_view({})["events"], ["assigned", "comment", "signoff", "recheck", "checks"])

    def test_payloads(self):
        event = Event("comment", "Retail <wave 2>", "ana commented on t.c", "Ping <!channel> & see\nline two",
                      "https://app.example/#find?project=p")
        slack = webhook_payload(SLACK, event)["text"]
        self.assertIn("*Retail &lt;wave 2&gt;*", slack)
        self.assertIn("&lt;!channel&gt; &amp; see\n> line two", slack)
        self.assertIn("<https://app.example/#find?project=p|Open in Schema Compass>", slack)
        card = webhook_payload("https://prod-1.westus.logic.azure.com/workflows/x", event)
        content = card["attachments"][0]["content"]
        self.assertEqual(content["type"], "AdaptiveCard")
        self.assertEqual(content["actions"][0]["url"], "https://app.example/#find?project=p")
        self.assertIn("[Open in Schema Compass](https://app.example", webhook_payload(
            "https://acme.webhook.office.com/x", event)["text"])

    def test_channel_kind_matches_whole_host_names(self):
        self.assertEqual(channel_kind(SLACK), "slack")
        self.assertEqual(channel_kind("https://prod-1.westus.logic.azure.com/x"), "workflow")
        self.assertEqual(channel_kind("https://acme.webhook.office.com/x"), "text")
        for lookalike in ("https://evilslack.com/x", "https://hooks.example/slack.com", "https://xlogic.azure.com/x"):
            self.assertEqual(channel_kind(lookalike), "text")

    def test_smtp_from_env(self):
        self.assertIsNone(SmtpConfig.from_env({"SCHEMA_COMPASS_SMTP_HOST": "smtp.x"}))
        ssl = SmtpConfig.from_env({"SCHEMA_COMPASS_SMTP_HOST": "smtp.x", "SCHEMA_COMPASS_SMTP_FROM": "a@x.com",
                                   "SCHEMA_COMPASS_SMTP_SECURITY": "SSL"})
        self.assertEqual((ssl.port, ssl.security), (465, "ssl"))


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Workspace(self.tmp.name)
        self.project = self.ws.seed_demo(ROOT / "samples")
        self.notifier = FakeNotifier()
        self.client = TestClient(create_app(self.ws, notifier=self.notifier), headers=CSRF)
        self.base = f"/api/projects/{self.project.id}"

    def tearDown(self):
        self.tmp.cleanup()

    def settings(self, **body):
        return self.client.put(f"{self.base}/notifications", json=body)

    def assign(self, assignee, by="ana@example.com", column="order_status"):
        return self.client.post(f"{self.base}/assign", json=dict(target_table="lumen.sales.orders",
                                                                 target_column=column, assignee=assignee, by=by))

    def comment(self, author, body, column="order_status"):
        return self.client.post(f"{self.base}/comments", json=dict(target_table="lumen.sales.orders",
                                                                   target_column=column, author=author, body=body))

    def test_settings_saved_hidden_and_checked(self):
        self.assertEqual(self.settings(webhook="https://example.com/hook").status_code, 400)
        self.assertEqual(self.settings(events=["nope"]).status_code, 400)
        saved = self.settings(webhook=SLACK, events=["assigned", "signoff"], email=False)
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual((saved.json()["webhook_host"], saved.json()["events"], saved.json()["email"]),
                         ("hooks.slack.com", ["assigned", "signoff"], False))
        self.assertNotIn(SLACK, saved.text)
        self.assertNotIn(SLACK, self.client.get(self.base).text)
        self.assertNotIn(SLACK, str(self.client.get("/api/projects").json()))
        kept = self.settings(webhook=None, events=["comment"]).json()  # None keeps the webhook
        self.assertTrue(kept["webhook_set"])
        self.assertFalse(self.settings(webhook="").json()["webhook_set"])
        self.assertIn("notifications_changed", {a["action"] for a in self.client.get(f"{self.base}/audit").json()})

    def test_assignment_posts_and_emails_the_assignee(self):
        self.settings(webhook=SLACK)
        self.assertEqual(self.assign("ravi@example.com").status_code, 200)
        url, payload = self.notifier.posts[0]
        self.assertEqual(url, SLACK)
        self.assertIn("ana@example.com assigned lumen.sales.orders.order_status to ravi@example.com", payload["text"])
        self.assertIn(f"/#find?project={self.project.id}&table=lumen.sales.orders&column=order_status", payload["text"])
        mail = self.notifier.mails[0]
        self.assertEqual((mail["To"], mail["From"]), ("ravi@example.com", "compass@example.com"))
        self.assertTrue(mail["Subject"].startswith("[Retail acquisition] ana@example.com assigned"))
        self.assertIn("Open it in Schema Compass: http://testserver/#find?project=", mail.get_content())
        self.assign("ana@example.com")  # assigning yourself sends no email
        self.assertEqual(len(self.notifier.mails), 1)
        self.assign("")  # clearing the assignee says nothing
        self.assertEqual(len(self.notifier.posts), 2)
        log = [a for a in self.client.get(f"{self.base}/audit").json() if a["action"] == "notification_sent"]
        self.assertEqual({(a["channel"], a["to"]) for a in log}, {("webhook", "hooks.slack.com"),
                                                                  ("email", "ravi@example.com")})

    def test_comments_email_the_people_involved(self):
        self.assign("ravi@example.com")
        self.comment("mei@example.com", "Which status column does finance use?")
        self.comment("Ana", "Asking finance.")  # a name, not an email: nobody to email it to
        self.comment("ravi@example.com", "It's ORD_STAT_CD.")
        to = [m["To"] for m in self.notifier.mails]
        # assigned -> ravi; mei's comment -> ravi; Ana's -> ravi and mei; ravi's own -> mei (Ana has no email)
        self.assertEqual(to, ["ravi@example.com", "ravi@example.com", "ravi@example.com", "mei@example.com",
                              "mei@example.com"])
        self.assertIn("It's ORD_STAT_CD.", self.notifier.mails[-1].get_content())
        self.assertEqual(self.notifier.posts, [])  # no webhook set

    def test_event_choices_and_email_switch(self):
        self.settings(webhook=SLACK, events=["signoff"], email=False)
        self.assign("ravi@example.com")
        self.comment("mei@example.com", "hi")
        self.assertEqual((self.notifier.posts, self.notifier.mails), ([], []))

    def test_without_smtp_nothing_is_emailed(self):
        notifier = FakeNotifier(smtp=None)
        client = TestClient(create_app(self.ws, notifier=notifier), headers=CSRF)
        self.assertFalse(client.get(f"{self.base}/notifications").json()["email_available"])
        client.post(f"{self.base}/assign", json=dict(target_table="lumen.sales.orders", target_column="order_status",
                                                     assignee="ravi@example.com", by="ana"))
        self.assertEqual(notifier.mails, [])

    def test_failures_are_logged_and_never_break_the_request(self):
        notifier = FakeNotifier(fail=True)
        client = TestClient(create_app(self.ws, notifier=notifier), headers=CSRF)
        client.put(f"{self.base}/notifications", json=dict(webhook=SLACK))
        response = client.post(f"{self.base}/assign", json=dict(target_table="lumen.sales.orders",
                                                                target_column="order_status", assignee="x", by="ana"))
        self.assertEqual(response.status_code, 200)
        failed = [a for a in client.get(f"{self.base}/audit").json() if a["action"] == "notification_failed"]
        self.assertEqual(failed[0]["error"], "the channel answered 404")
        recent = client.get(f"{self.base}/notifications").json()["recent"]
        self.assertEqual(recent[0]["action"], "notification_failed")
        test = client.post(f"{self.base}/notifications/test")
        self.assertEqual(test.status_code, 400)
        self.assertIn("the channel answered 404", test.json()["detail"])

    def test_test_message(self):
        self.assertIn("Add a webhook URL first", self.client.post(f"{self.base}/notifications/test").json()["detail"])
        self.settings(webhook=SLACK)
        self.assertEqual(self.client.post(f"{self.base}/notifications/test").status_code, 200)
        self.assertIn("This is a test message", self.notifier.posts[0][1]["text"])

    def test_sign_off_and_recheck_post_to_the_channel(self):
        self.settings(webhook=SLACK)
        for column in ("return_id", "order_id", "product_id", "return_quantity", "return_reason", "refund_amount",
                       "return_date"):
            self.client.post(f"{self.base}/feedback", json=dict(target_table="returns", target_column=column,
                                                                decision="no_source", reviewer="qa"))
        signed = self.client.post(f"{self.base}/signoffs", json=dict(target_table="returns", by="ana", note="Wave 1"))
        self.assertEqual(signed.status_code, 200, signed.text)
        text = self.notifier.posts[-1][1]["text"]
        self.assertIn("ana signed off lumen.sales.returns as version 1\n> Wave 1", text)
        self.assertIn(f"/#reviews?project={self.project.id}", text)
        target = (ROOT / "samples" / "retail-acquisition" / "target_metadata.csv").read_text().splitlines()
        trimmed = "\n".join(line for line in target if "refund_amount" not in line)
        upload = self.client.post(f"{self.base}/metadata/target", files=dict(file=("target.csv", trimmed)))
        self.assertEqual(upload.json()["stale_decisions"], 1, upload.text)
        self.assertIn("uploaded new target metadata: 1 decision to recheck", self.notifier.posts[-1][1]["text"])

    def test_only_owners_see_settings(self):
        auth = AuthConfig(mode="proxy", admins={"ana@example.com"})
        owner = TestClient(create_app(self.ws, auth=auth, notifier=self.notifier),
                           headers=dict(CSRF, **{"X-Forwarded-Email": "ana@example.com"}))
        owner.post(f"{self.base}/members", json=dict(email="bo@example.com", role="reviewer"))
        owner.put(f"{self.base}/notifications", json=dict(webhook=SLACK))
        reviewer = TestClient(create_app(self.ws, auth=auth, notifier=self.notifier),
                              headers=dict(CSRF, **{"X-Forwarded-Email": "bo@example.com"}))
        self.assertEqual(reviewer.get(f"{self.base}/notifications").status_code, 403)
        self.assertEqual(reviewer.put(f"{self.base}/notifications", json=dict(webhook="")).status_code, 403)
        self.assertEqual(reviewer.post(f"{self.base}/notifications/test").status_code, 403)
        self.assertNotIn(SLACK, reviewer.get(self.base).text)


if __name__ == "__main__":
    unittest.main()
