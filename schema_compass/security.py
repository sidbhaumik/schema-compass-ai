"""Identity, project roles, CSRF protection, security headers and rate limits.

Identity modes (SCHEMA_COMPASS_AUTH):

* ``local``  single-user use on your own machine. Everyone who can reach the server is the
             owner of everything, and identity headers are ignored so they cannot be spoofed.
* ``proxy``  behind an identity-aware proxy (Databricks Apps, oauth2-proxy, an SSO gateway).
             The user comes from a header the proxy sets (default ``X-Forwarded-Email``);
             requests without it are rejected. Only use this mode when clients cannot reach the
             server except through the proxy, because the proxy is what makes the header honest.

When running inside Databricks Apps and SCHEMA_COMPASS_AUTH is unset, ``proxy`` is used.
"""
from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass, field

from fastapi import HTTPException, Request
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

ROLES = ("viewer", "reviewer", "owner")
RANK = {role: i for i, role in enumerate(ROLES)}
CSRF_HEADER = "x-schema-compass"
LOCAL_USER = "local"

CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; "
       "frame-ancestors 'none'")
DOCS_PATHS = ("/docs", "/redoc", "/openapi.json")


@dataclass
class Principal:
    email: str
    is_admin: bool
    mode: str

    @property
    def is_local(self) -> bool:
        return self.mode == "local"


@dataclass
class AuthConfig:
    mode: str = "local"
    header: str = "x-forwarded-email"
    admins: set[str] = field(default_factory=set)
    creators: str = "everyone"  # who may create projects: everyone | admins

    @classmethod
    def from_env(cls, env=None) -> "AuthConfig":
        env = os.environ if env is None else env
        mode = (env.get("SCHEMA_COMPASS_AUTH") or "").strip().lower()
        if not mode:
            mode = "proxy" if env.get("DATABRICKS_APP_NAME") or env.get("DATABRICKS_APP_PORT") else "local"
        if mode not in {"local", "proxy"}:
            raise ValueError("SCHEMA_COMPASS_AUTH must be 'local' or 'proxy'.")
        admins = {a.strip().casefold() for a in (env.get("SCHEMA_COMPASS_ADMINS") or "").split(",") if a.strip()}
        creators = (env.get("SCHEMA_COMPASS_PROJECT_CREATORS") or "everyone").strip().lower()
        if creators not in {"everyone", "admins"}:
            raise ValueError("SCHEMA_COMPASS_PROJECT_CREATORS must be 'everyone' or 'admins'.")
        header = (env.get("SCHEMA_COMPASS_USER_HEADER") or "x-forwarded-email").strip().lower()
        return cls(mode=mode, header=header, admins=admins, creators=creators)

    def principal(self, request: Request) -> Principal:
        if self.mode == "local":
            return Principal(LOCAL_USER, True, "local")
        email = (request.headers.get(self.header) or "").strip()
        if not email:
            raise HTTPException(401, "Sign-in required. This server expects requests through an identity proxy.")
        return Principal(email, email.casefold() in self.admins, "proxy")

    def can_create(self, who: Principal) -> bool:
        return who.is_admin or self.creators == "everyone"


def role_for(who: Principal, meta: dict) -> str | None:
    """Effective role of a user on a project, or None when they may not see it."""
    if who.is_admin:
        return "owner"
    members = {k.casefold(): v for k, v in (meta.get("members") or {}).items()}
    role = members.get(who.email.casefold())
    if role:
        return role
    if not members:  # projects created before roles existed: shared with everyone signed in
        return "reviewer"
    if meta.get("visibility") == "everyone":
        return "viewer"
    return None


def require(who: Principal, meta: dict, needed: str) -> str:
    role = role_for(who, meta)
    if role is None:
        raise HTTPException(404, "Project not found.")
    if RANK[role] < RANK[needed]:
        raise HTTPException(403, f"This needs the {needed} role on the project; you are a {role}.")
    return role


class SecurityMiddleware(BaseHTTPMiddleware):
    """CSRF check on state-changing requests and security headers on every response."""

    async def dispatch(self, request, call_next):
        if request.method not in {"GET", "HEAD", "OPTIONS"} and request.headers.get(CSRF_HEADER) != "1":
            return JSONResponse({"detail": "Missing request header; reload the page and try again."}, status_code=403)
        response = await call_next(request)
        headers = response.headers
        headers.setdefault("X-Content-Type-Options", "nosniff")
        headers.setdefault("Referrer-Policy", "same-origin")
        headers.setdefault("X-Frame-Options", "DENY")
        headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        if not request.url.path.startswith(DOCS_PATHS):
            headers.setdefault("Content-Security-Policy", CSP)
        if request.url.path.startswith("/api/"):
            headers.setdefault("Cache-Control", "no-store")
        return response


class RateLimiter:
    """Small in-memory sliding-window limiter, keyed by user and action."""

    LIMITS = {  # action: (requests, per seconds)
        "ai": (60, 3600),
        "upload": (60, 3600),
        "bulk": (30, 3600),
        "write": (600, 3600),
        "check": (60, 3600),  # each data check runs a query on a SQL warehouse
        "browse": (300, 3600),  # listing catalogs and schemas
    }

    def __init__(self, limits: dict | None = None):
        self.limits = dict(self.LIMITS, **(limits or {}))
        self._hits: dict[tuple[str, str], list[float]] = {}
        self._lock = threading.Lock()

    def check(self, key: str, action: str):
        allowed, window = self.limits[action]
        now = time.monotonic()
        with self._lock:
            hits = [t for t in self._hits.get((key, action), []) if now - t < window]
            if len(hits) >= allowed:
                retry = int(window - (now - hits[0])) + 1
                raise HTTPException(429, f"Too many {action} requests. Try again in {retry // 60 + 1} minute(s).",
                                    headers={"Retry-After": str(retry)})
            hits.append(now)
            self._hits[(key, action)] = hits
