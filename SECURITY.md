# Security policy

## Reporting a vulnerability

Please **do not open a public issue** for security problems. Report them privately through GitHub's [private vulnerability reporting](https://github.com/sidbhaumik/schema-compass-ai/security/advisories/new) for this repository. Include steps to reproduce, the version (shown at `/healthz`), and the deployment mode (single-user, behind a sign-in proxy, or Databricks Apps).

You can expect an acknowledgement within 5 business days. Fixes are released as a new version, and the release notes credit reporters who want to be named.

## Supported versions

Only the latest release receives security fixes.

## Security model

Schema Compass works with **metadata only**: table and column names, descriptions and types. It never reads data rows. If an administrator names a SQL warehouse, data checks bring back counts, and the Unity Catalog import reads names, types and comments from `information_schema`.

| Mode | Who can use it | Identity |
| --- | --- | --- |
| `local` (default) | Whoever can reach the port. Intended for one person on their own machine. | None. Identity headers are ignored, so they cannot be spoofed. |
| `proxy` | Only people signed in through your identity-aware proxy (Databricks Apps, oauth2-proxy, an SSO gateway). | Taken from a header the proxy sets (`X-Forwarded-Email` by default). Requests without it are rejected. |

In `proxy` mode, **the server must not be reachable except through the proxy**. The proxy is what makes the identity header trustworthy. Databricks Apps meets this requirement automatically.

Protections in place:
- **Project roles** (viewer, reviewer, owner) and workspace admins. Projects are private to their members by default. Non-members get "not found", so a project's existence isn't revealed.
- **CSRF protection:** every state-changing request needs a custom header that browsers won't send cross-site.
- **Browser hardening:** a strict Content-Security-Policy with no inline scripts, `X-Frame-Options: DENY`, `nosniff` and no-store caching for API responses.
- **Rate limits** on uploads, bulk mapping, AI review and other writes.
- **Upload hardening:** a 25 MB file limit, row and column limits, and Excel zip-bomb and fake-file checks.
- **Backups are checked like uploads:** the decision log is JSON rather than a database file, every value is validated before it is stored, and a project appears only if the whole backup can be read. Backups leave out members and the notification webhook.
- **Formula-injection protection** in CSV exports.
- **Activity log** per project (uploads, membership changes, decisions, deletions), visible to owners.
- **Supply chain:** pinned dependencies (`requirements.lock`), weekly Dependabot updates, `pip-audit` in CI and CodeQL analysis.

Known limits:
- There's no built-in password login. Use your organization's sign-in through a proxy.
- Rate limits are per server process and reset on restart.
- When AI review is enabled, the target field's metadata, the top candidates' metadata and related document snippets are sent to the Anthropic API.
