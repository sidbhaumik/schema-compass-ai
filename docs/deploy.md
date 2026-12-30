# Deploying Schema Compass for a team

On your own machine, Schema Compass runs in single-user mode and needs no setup. This guide covers sharing it with a team: how sign-in and roles work, and how to run it on Docker, a VM or Databricks Apps. For every setting, see [configuration.md](configuration.md). For the security model, see [SECURITY.md](../SECURITY.md).

## Sign-in modes

Set the mode with `SCHEMA_COMPASS_AUTH`:

| Mode | Use it for | How identity works |
| --- | --- | --- |
| `local` (default) | One person on their own machine | No sign-in. Whoever reaches the port can do everything, so keep it on `127.0.0.1`. |
| `proxy` | Teams | Users sign in through your identity-aware proxy (Databricks Apps, oauth2-proxy, an SSO gateway). The proxy passes their email in `X-Forwarded-Email`, and requests without it are rejected. Databricks Apps turns this mode on automatically. |

There's no built-in password login, by design: use the sign-in your organization already has. In `proxy` mode, make sure the server is reachable **only** through the proxy, because the proxy is what makes the identity header trustworthy.

## Roles

In `proxy` mode each project has members with one of three roles:

| Role | Can |
| --- | --- |
| Viewer | Search, see recommendations and decisions, export spreadsheets |
| Reviewer | Everything a viewer can, plus approve or reject mappings, comment and assign fields, set table rules, value mappings and data quality rules, add documents, run bulk mapping and use AI review |
| Owner | Everything a reviewer can, plus sign off tables, replace metadata, remove documents, manage members and visibility, view the activity log, download a backup, and delete the project or bring it back |

- **Owners:** whoever creates a project is its owner. Admins (`SCHEMA_COMPASS_ADMINS`) are owners of every project.
- **Visibility:** new projects are visible only to their members. An owner adds people in **Project setup → Sharing**, or opens the project to everyone signed in, as viewers.
- **Older projects:** projects created before roles existed stay open to everyone signed in, as reviewers, until an owner adds members.
- **Activity log:** every upload, membership change, decision and deletion is recorded per project.
- **Restoring a deleted project:** deleting a project only hides it. An owner or administrator can bring it back from **Project setup → Deleted projects**.
- **Backups:** an owner can save a project as one file with **Project setup → Download backup**. Anyone who can create projects can turn it into a new project with **New → Restore a backup**, on this server or another. The person restoring it becomes its owner. Members and the notification webhook aren't in the file, so add them again. For scheduled backups of every project, copy the storage folder or volume.
- **Trusting a backup:** a backup is an ordinary file that someone could edit, so the names on its decisions, sign-offs and activity are only as reliable as the file. Restored projects say so in **Project setup**, and the activity log records who restored them.

## Docker

Run the published image behind your sign-in proxy, with a persistent volume for projects:

```bash
docker run -d --name schema-compass -p 127.0.0.1:8000:8000 -v compass-data:/data \
  -e SCHEMA_COMPASS_AUTH=proxy -e SCHEMA_COMPASS_ADMINS=you@company.com \
  ghcr.io/sidbhaumik/schema-compass-ai:<version>
```

Point your proxy at port 8000 on the same host. To enable AI review, add `-e ANTHROPIC_API_KEY=...`. To upgrade, remove the container and start the new version with the same volume. To build the image yourself instead, clone the repository and run `docker build -t schema-compass .`.

## Any VM

```bash
SCHEMA_COMPASS_AUTH=proxy SCHEMA_COMPASS_ADMINS=you@company.com \
  python -m schema_compass.cli serve --host 127.0.0.1 --home /srv/schema-compass
```

Run your sign-in proxy on the same machine and forward to `127.0.0.1:8000`. Back up the `--home` folder.

## Databricks Apps

Databricks handles sign-in, each decision records the user's email, and projects persist on a Unity Catalog volume.

You need Databricks CLI v1.0 or later, signed in with `databricks auth login --profile <profile>`. Add `--profile <profile>` to each command below.

1. **Create storage for projects.** App disks are wiped on every restart, so projects live on a Unity Catalog volume.
   ```bash
   databricks schemas create schema_compass <catalog>
   databricks volumes create <catalog> schema_compass app_data MANAGED
   ```
2. **Create the app** with read and write access to that volume. [`app.yaml`](../app.yaml) expects the resource key `data-volume`. Run it on one instance, because the app keeps a local working copy of the volume.
   ```bash
   databricks apps create --json '{"name": "schema-compass", "compute_min_instances": 1, "compute_max_instances": 1,
     "resources": [{"name": "data-volume", "uc_securable": {"securable_full_name": "<catalog>.schema_compass.app_data",
     "securable_type": "VOLUME", "permission": "WRITE_VOLUME"}}]}'
   ```
3. **Upload the app files and deploy.** Only `schema_compass/`, `samples/`, `app.yaml` and `requirements.txt` are needed.
   ```bash
   mkdir -p /tmp/sc-app && cp -R schema_compass samples app.yaml requirements.txt /tmp/sc-app/
   databricks workspace import-dir /tmp/sc-app /Workspace/Users/<you>/schema-compass --overwrite
   databricks apps deploy schema-compass --source-code-path /Workspace/Users/<you>/schema-compass
   ```
4. **Open the app URL** shown by `databricks apps get schema-compass`, and grant your team **Can use** on the app.
   - **To make yourself an admin,** add `SCHEMA_COMPASS_ADMINS` with your email to the `env` section of the `app.yaml` you upload. Don't commit real addresses to a public repository.
   - **To update later,** repeat step 3.

- **Enabling AI review:** add a secret resource with the key `anthropic-api-key` holding your Anthropic key, uncomment the two lines at the end of `app.yaml`, and redeploy.
- **Enabling email notifications:** add a secret resource with the key `smtp-password` holding your mail account's password, uncomment the SMTP lines at the end of `app.yaml`, fill in your mail server and sender, and redeploy. Your workspace must allow the app to reach the mail server and, for team channels, Slack or Teams. See [Notifications](configuration.md#notifications).
- **Enabling data checks and Unity Catalog import:** in the app's settings, add a **SQL warehouse** resource with the key `sql-warehouse` and **Can use**, then under **User authorization** add the `sql` scope, so checks run with each person's own access. Uncomment the data checks lines in `app.yaml` and redeploy. People need `SELECT` on the target tables they check. See [Data checks](configuration.md#data-checks) and [Unity Catalog import](configuration.md#unity-catalog-import).
- **Checking startup:** run `databricks apps logs schema-compass`. The log line `restored N files from /Volumes/...` confirms that storage is connected.
- **Idle shutdown:** the app's compute stops when idle, so the first visit after a quiet spell can take a minute.
