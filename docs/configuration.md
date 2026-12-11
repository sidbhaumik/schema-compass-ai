# Configuration

Every setting for the server (`python -m schema_compass.cli serve`, the Docker image and Databricks Apps). Flags go after `serve`, except `--embedding-model`, which goes before it.

| Setting | Flag | Environment variable | Default |
| --- | --- | --- | --- |
| Sign-in mode | | `SCHEMA_COMPASS_AUTH` (`local` or `proxy`) | `local`; `proxy` on Databricks Apps |
| Admins (owner of every project) | | `SCHEMA_COMPASS_ADMINS` (comma-separated emails) | none |
| Who can create projects | | `SCHEMA_COMPASS_PROJECT_CREATORS` (`everyone` or `admins`) | `everyone` |
| Identity header set by the proxy | | `SCHEMA_COMPASS_USER_HEADER` | `X-Forwarded-Email` |
| Project storage | `--home` | `SCHEMA_COMPASS_HOME` | `./workspace` (`/data` in Docker) |
| Durable storage on a Unity Catalog volume | | `SCHEMA_COMPASS_VOLUME` (`/Volumes/<catalog>/<schema>/<volume>`) | off |
| Host / port | `--host` / `--port` | `HOST` / `PORT` (or `DATABRICKS_APP_PORT`) | `127.0.0.1` / `8000` |
| Skip the sample project on first run | `--no-demo` | | the Retail acquisition sample is created |
| AI review | `--no-ai` to disable | `ANTHROPIC_API_KEY`, `SCHEMA_COMPASS_MODEL`, `SCHEMA_COMPASS_EFFORT` | off without a key; `claude-opus-5-5` at `medium` effort |
| Embeddings | `--embedding-model` | `SCHEMA_COMPASS_EMBEDDINGS` | off |
| Email notifications | | `SCHEMA_COMPASS_SMTP_HOST`, `SCHEMA_COMPASS_SMTP_FROM`, and optionally `SCHEMA_COMPASS_SMTP_PORT`, `SCHEMA_COMPASS_SMTP_USER`, `SCHEMA_COMPASS_SMTP_PASSWORD`, `SCHEMA_COMPASS_SMTP_SECURITY` (`starttls`, `ssl` or `none`) | off; port 587 with `starttls` (465 with `ssl`) |
| Links in notifications | | `SCHEMA_COMPASS_PUBLIC_URL` (the address people open the app at) | taken from the request (`X-Forwarded-Host` behind a proxy) |
| Extra webhook hosts | | `SCHEMA_COMPASS_WEBHOOK_HOSTS` (comma-separated; `*.` wildcards allowed) | Slack and Microsoft Teams only |

## Notifications

Project owners set them under **Project setup → Notifications**:

- **Team channel:** a Slack or Microsoft Teams webhook URL. The channel gets a message, with a link back to the field, when a field is assigned, someone comments, a table is signed off, or a metadata upload leaves decisions to recheck. Owners pick which of these to send, and **Send a test message** checks the URL.
- **Email:** when a field is assigned to someone, they get an email. When someone comments on a field, its assignee and everyone who commented on it before get one. The author doesn't, and nobody gets email about their own action. Email only goes to people recorded by email address, which is always the case behind sign-in. It needs the SMTP settings above, and owners can turn it off per project.

Delivery happens in the background, so a slow or broken channel never holds up the app. Each message sent, or failure with its reason, is recorded in the project's activity, and the last five show under **Recent deliveries**.

Anyone with a webhook URL can post to its channel. Only owners can see or change one; the app shows just its host and last four characters. To stop the setting being used to reach other servers, webhooks must use `https` and go to Slack or Teams hosts (`hooks.slack.com`, `*.webhook.office.com`, `*.logic.azure.com`, `*.environment.api.powerplatform.com`). An admin can allow more with `SCHEMA_COMPASS_WEBHOOK_HOSTS`, for example a self-hosted Mattermost.

## AI review

Claude reads the target definition, the top five candidates and the related document passages. It returns a verdict, a confidence score and a one-line rationale for each candidate, plus a suggested load rule for the best one, such as `CASE WHEN OPT_IN_FLG = 'Y' THEN TRUE ELSE FALSE END`. Its confidence is blended (60%) with the built-in score.

1. Get an API key from the [Claude Console](https://platform.claude.com/).
2. Start the server with `ANTHROPIC_API_KEY` set:
   ```bash
   export ANTHROPIC_API_KEY=sk-ant-...        # Windows PowerShell: $env:ANTHROPIC_API_KEY="sk-ant-..."
   python -m schema_compass.cli serve
   ```
3. Tick **AI review with Claude** under the search box. In bulk mapping, AI review is limited to 50 fields per upload to keep costs predictable.

If the API can't be reached, you get the standard ranking and a note in **How we found this**. AI review hasn't been scored on the [independent benchmark](../benchmarks/README.md) yet, so its accuracy gain isn't measured.

## Embeddings

Embeddings add a meaning-based similarity signal on top of keyword matching. The model runs locally, and its vectors are cached. On the benchmark they help most together with a [project glossary](../README.md#4-write-a-glossary-recommended).

```bash
pip install -r requirements-semantic.txt
SCHEMA_COMPASS_EMBEDDINGS=sentence-transformers/all-MiniLM-L6-v2 python -m schema_compass.cli serve
```

The first start downloads the model, about 90 MB.

## Limits

| Limit | Value |
| --- | --- |
| Upload size | 25 MB per file |
| Rows / columns per metadata or list file | 250,000 rows, 200 columns |
| Glossary | 2,000 equivalences per project, terms up to 100 characters |
| Bulk mapping | 5,000 columns per upload (50 with AI review) |
| Rate limits per user per hour | 60 uploads, 30 bulk runs, 60 AI reviews, 600 other changes |
