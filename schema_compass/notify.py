"""Notifications: a project's team channel (Slack or Microsoft Teams webhook) and email to the people a field
involves. Delivery runs in the background and never blocks or fails the request that caused it; every attempt
is written to the project's activity log."""
from __future__ import annotations

import fnmatch
import os
import smtplib
import ssl
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from email.message import EmailMessage
from urllib.parse import quote, urlsplit

import httpx

from .workspace import valid_email

EVENTS = {
    "assigned": "A field is assigned to someone",
    "comment": "Someone comments on a field",
    "signoff": "A table is signed off",
    "recheck": "A metadata upload leaves decisions to recheck",
    "checks": "Data checks find rows that break the rules",
}
EMAIL_EVENTS = ("assigned", "comment")
DEFAULT_HOSTS = ("hooks.slack.com", "*.webhook.office.com", "*.logic.azure.com", "*.environment.api.powerplatform.com")
MAX_URL = 500


def allowed_hosts(env=None) -> list[str]:
    env = os.environ if env is None else env
    extra = [h.strip().lower() for h in (env.get("SCHEMA_COMPASS_WEBHOOK_HOSTS") or "").split(",") if h.strip()]
    return list(DEFAULT_HOSTS) + extra


def check_webhook(url: str, hosts: list[str]) -> str:
    """The webhook URL if it's https on an allowed host. Raises ValueError saying what's wrong."""
    url = (url or "").strip()
    if len(url) > MAX_URL:
        raise ValueError("That webhook URL is too long.")
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    try:
        port = parts.port
    except ValueError:
        port = -1
    if parts.scheme != "https" or not host or parts.username or parts.password or port == -1:
        raise ValueError("Paste the webhook URL your Slack or Teams channel gave you; it starts with https://.")
    if not any(fnmatch.fnmatchcase(host, pattern) for pattern in hosts):
        raise ValueError(f"Webhooks can only go to Slack or Microsoft Teams ({host} isn't one). A server admin can "
                         "allow other hosts with SCHEMA_COMPASS_WEBHOOK_HOSTS.")
    # Slack and Teams use the standard port; hosts an admin allowed (a self-hosted chat server) may use any
    if port not in (None, 443) and not any(fnmatch.fnmatchcase(host, p) for p in hosts if p not in DEFAULT_HOSTS):
        raise ValueError("Paste the webhook URL your Slack or Teams channel gave you; it starts with https://.")
    return url


def settings_view(meta: dict) -> dict:
    """A project's notification settings with the webhook URL hidden: it lets anyone post to the channel."""
    s = meta.get("notify") or {}
    url = s.get("webhook") or ""
    return dict(webhook_set=bool(url), webhook_host=urlsplit(url).hostname if url else None,
                webhook_hint=f"…{url[-4:]}" if url else None,
                events=[e for e in s.get("events", list(EVENTS)) if e in EVENTS], email=bool(s.get("email", True)))


@dataclass
class Event:
    kind: str
    project: str
    title: str             # one line: "Ana assigned lumen.sales.orders.order_status to ravi@example.com"
    body: str = ""         # optional detail, such as the comment text
    link: str | None = None
    recipients: list[str] = field(default_factory=list)  # email addresses


def field_link(base: str | None, pid: str, table: str, column: str | None) -> str | None:
    if not base:
        return None
    query = f"project={quote(pid)}&table={quote(table)}" + (f"&column={quote(column)}" if column else "")
    return f"{base.rstrip('/')}/#find?{query}"


def public_base(request) -> str | None:
    """The address people use to reach the app: SCHEMA_COMPASS_PUBLIC_URL, else what the proxy forwarded."""
    configured = os.environ.get("SCHEMA_COMPASS_PUBLIC_URL")
    if configured:
        return configured.rstrip("/")
    host = request.headers.get("x-forwarded-host") or request.headers.get("host")
    if not host:
        return None
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme
    return f"{proto}://{host.split(',')[0].strip()}"


def _slack(text: str) -> str:
    """Slack reads <...> as links and mentions (<!channel> pings everyone), so user text is escaped."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _on(host: str, domain: str) -> bool:
    """True when host is domain itself or a subdomain of it (never a look-alike such as evil-domain)."""
    return host == domain or host.endswith("." + domain)


def channel_kind(url: str) -> str:
    """slack, workflow (Teams Workflows, which take an Adaptive Card) or text (anything else)."""
    host = (urlsplit(url).hostname or "").lower()
    if _on(host, "slack.com"):
        return "slack"
    if _on(host, "logic.azure.com") or _on(host, "environment.api.powerplatform.com"):
        return "workflow"
    return "text"


def webhook_payload(url: str, event: Event) -> dict:
    kind = channel_kind(url)
    esc = _slack if kind == "slack" else (lambda s: s)
    body = esc(event.body[:600]).replace("\n", "\n> ") if event.body else ""
    text = f"*{esc(event.project)}*: {esc(event.title)}" + (f"\n> {body}" if body else "")
    if event.link:
        text += f"\n<{event.link}|Open in Schema Compass>" if kind == "slack" else f"\n[Open in Schema Compass]({event.link})"
    if kind == "workflow":  # Teams workflows take a card
        blocks = [dict(type="TextBlock", text=event.project, weight="Bolder", wrap=True),
                  dict(type="TextBlock", text=event.title, wrap=True)]
        if event.body:
            blocks.append(dict(type="TextBlock", text=event.body[:600], wrap=True, isSubtle=True))
        card = dict(type="AdaptiveCard", version="1.4", body=blocks,
                    **({"actions": [dict(type="Action.OpenUrl", title="Open in Schema Compass", url=event.link)]}
                       if event.link else {}))
        return dict(type="message", attachments=[dict(contentType="application/vnd.microsoft.card.adaptive",
                                                      content=card)])
    return dict(text=text)


@dataclass
class SmtpConfig:
    host: str
    sender: str
    port: int = 587
    user: str | None = None
    password: str | None = None
    security: str = "starttls"  # starttls, ssl or none

    @classmethod
    def from_env(cls, env=None) -> "SmtpConfig | None":
        env = os.environ if env is None else env
        host, sender = env.get("SCHEMA_COMPASS_SMTP_HOST"), env.get("SCHEMA_COMPASS_SMTP_FROM")
        if not host or not sender:
            return None
        security = (env.get("SCHEMA_COMPASS_SMTP_SECURITY") or "starttls").lower()
        port = int(env.get("SCHEMA_COMPASS_SMTP_PORT") or (465 if security == "ssl" else 587))
        return cls(host=host, sender=sender, port=port, user=env.get("SCHEMA_COMPASS_SMTP_USER"),
                   password=env.get("SCHEMA_COMPASS_SMTP_PASSWORD"), security=security)


class Notifier:
    """Sends events. post_json and send_mail are the transports; tests replace them."""

    def __init__(self, smtp: SmtpConfig | None = None, hosts: list[str] | None = None, background: bool = True):
        self.smtp = smtp
        self.hosts = hosts if hosts is not None else allowed_hosts()
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="notify") if background else None

    @classmethod
    def from_env(cls) -> "Notifier":
        return cls(SmtpConfig.from_env())

    @property
    def email_available(self) -> bool:
        return self.smtp is not None

    def post_json(self, url: str, payload: dict):
        response = httpx.post(url, json=payload, timeout=8, follow_redirects=False)
        if response.status_code >= 300:
            raise RuntimeError(f"the channel answered {response.status_code}")

    def send_mail(self, message: EmailMessage):
        s = self.smtp
        if s.security == "ssl":
            server = smtplib.SMTP_SSL(s.host, s.port, timeout=10, context=ssl.create_default_context())
        else:
            server = smtplib.SMTP(s.host, s.port, timeout=10)
        with server:
            if s.security == "starttls":
                server.starttls(context=ssl.create_default_context())
            if s.user:
                server.login(s.user, s.password or "")
            server.send_message(message)

    def email(self, event: Event, to: str) -> EmailMessage:
        message = EmailMessage()
        message["From"], message["To"] = self.smtp.sender, to
        message["Subject"] = f"[{event.project}] {event.title}"[:200]
        lines = [event.title]
        if event.body:
            lines += ["", event.body]
        if event.link:
            lines += ["", f"Open it in Schema Compass: {event.link}"]
        footer = ("You get this because a field in this project was assigned to you or you commented on it. "
                  + "A project owner can turn these emails off under Project setup > Notifications.")
        lines += ["", footer]
        message.set_content("\n".join(lines))
        return message

    def deliveries(self, settings: dict, event: Event) -> list[tuple[str, str, object]]:
        """(channel, target, work) for each message this event sends under the project's settings."""
        out = []
        if event.kind not in settings.get("events", list(EVENTS)):
            return out
        url = settings.get("webhook")
        if url:
            out.append(("webhook", urlsplit(url).hostname, lambda: self.post_json(url, webhook_payload(url, event))))
        if self.smtp and settings.get("email", True) and event.kind in EMAIL_EVENTS:
            for to in dict.fromkeys(r.strip() for r in event.recipients if valid_email(r.strip())):
                out.append(("email", to, lambda to=to: self.send_mail(self.email(event, to))))
        return out

    def send(self, settings: dict, event: Event, log) -> int:
        """Queue the event's messages. log(action, **details) records each outcome. Returns how many were queued."""
        jobs = self.deliveries(settings, event)
        for channel, target, work in jobs:
            def run(channel=channel, target=target, work=work):
                try:
                    work()
                    log("notification_sent", channel=channel, to=target, event=event.kind)
                except Exception as error:  # a broken channel must never break the app
                    log("notification_failed", channel=channel, to=target, event=event.kind,
                        error=str(error)[:300] or error.__class__.__name__)
            if self.pool:
                self.pool.submit(run)
            else:
                run()
        return len(jobs)

    def test(self, settings: dict, project: str, link: str | None) -> None:
        """Send a test message to the webhook now. Raises with the reason if it fails."""
        url = settings.get("webhook")
        if not url:
            raise ValueError("Add a webhook URL first.")
        event = Event("test", project, "Schema Compass can post to this channel. This is a test message.", link=link)
        try:
            self.post_json(url, webhook_payload(url, event))
        except httpx.HTTPError as error:
            raise RuntimeError(f"couldn't reach {urlsplit(url).hostname} ({error.__class__.__name__})") from None
