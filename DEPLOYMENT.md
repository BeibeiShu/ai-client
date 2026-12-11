# Production Deployment and Setup

This guide describes a reproducible Debian or Ubuntu deployment. Replace every placeholder with deployment-specific values. Keep credentials in protected environment files and never commit them.

## Operating system dependencies

Install Python 3.12, Node.js 26, npm 11, PostgreSQL and its development/contrib packages, and build tools. Install the pgvector package matching the installed PostgreSQL major version (commonly `postgresql-<major>-pgvector`). Also install `bubblewrap` (`bwrap`), `apparmor`, `libreoffice-impress`, `libreoffice-writer`, `libreoffice-calc`, and `fonts-noto-cjk`. These Office packages support document previews and CJK fonts. Enable AppArmor and configure a dedicated policy that permits the isolated document worker to execute `/usr/bin/bwrap` and access its required read-only `/etc/libreoffice` mounts. Confirm the policy with the distribution's AppArmor tools before enabling document isolation.

## PostgreSQL

Create a database role and database for the application, then enable the required extensions in that database. The role running migrations needs permission to create extensions.

```sql
CREATE ROLE <database_role> LOGIN PASSWORD '<database_password>';
CREATE DATABASE <database_name> OWNER <database_role>;
\connect <database_name>
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
```

Set `DATABASE_URL` to a `postgresql+psycopg://` URL for this database. Apply schema migrations with Alembic as described below; do not use a development database for production.

## Environment

Create `apps/api/.env` with restrictive permissions. Configure `DATABASE_URL`, `ADMIN_USERNAME`, `ADMIN_PASSWORD`, and a strong `AUTH_SECRET_KEY`. Configure provider variables only for providers in use: `AZURE_FOUNDRY_API_KEY`, `AZURE_FOUNDRY_BASE_URL`, `AZURE_FOUNDRY_EMBEDDING_DEPLOYMENT`, `AZURE_IMAGE_ENDPOINT`, `AZURE_IMAGE_API_KEY`, and `AZURE_IMAGE_DEPLOYMENT`. Set `RAG_CHUNK_THRESHOLD_CHARS` and `AUTH_COOKIE_NAME` as appropriate. Keep the file out of version control and logs.

Set `NEXT_PUBLIC_API_BASE_URL` at frontend build time to the public API origin, such as `https://<public-host>/api/v1`. If restricting browser access, configure the backend CORS origins using the application's settings. Build-time public values are included in the frontend bundle; never put credentials there.

## Install and build

From the repository root:

```sh
cd apps/api
python3.12 -m venv .venv
.venv/bin/pip install .
.venv/bin/alembic upgrade head
cd ../web
npm ci
NEXT_PUBLIC_API_BASE_URL=https://<public-host>/api/v1 npm run build
```

Run the API with `apps/api/.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000` from `apps/api`. Run the web process with `npm run start -- --hostname 127.0.0.1 --port 3000` from `apps/web`. Run each as a dedicated, unprivileged service user with access only to required application files and persistent data.

## systemd

Create `/etc/systemd/system/ai-client-api.service` and `/etc/systemd/system/ai-client-web.service`, substituting the installation path and service user. Store API settings in the protected API environment file.

```ini
[Unit]
Description=AI Client API
After=network.target postgresql.service

[Service]
User=<service-user>
WorkingDirectory=<install-path>/apps/api
EnvironmentFile=<install-path>/apps/api/.env
ExecStart=<install-path>/apps/api/.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

For the web unit, use `WorkingDirectory=<install-path>/apps/web` and `ExecStart=/usr/bin/npm run start -- --hostname 127.0.0.1 --port 3000`; set `User`, restart behavior, and install target as above. Load and enable the units with `systemctl daemon-reload`, `systemctl enable --now ai-client-api ai-client-web`, then inspect their status and journal on the host.

## Caddy reverse proxy

Configure DNS and firewall access for the public hostname. Route API requests to the backend and the remaining requests to the frontend. This allows the frontend to use the same public origin:

```caddyfile
<public-host> {
    handle /api/* {
        reverse_proxy 127.0.0.1:8000
    }
    handle {
        reverse_proxy 127.0.0.1:3000
    }
}
```

Caddy obtains and renews HTTPS certificates when DNS and inbound HTTP/HTTPS access are configured correctly. If serving the API on a separate hostname, add a separate site proxying to `127.0.0.1:8000`, set `NEXT_PUBLIC_API_BASE_URL` to that API origin plus `/api/v1`, and configure allowed CORS origins accordingly.

## Health checks

After starting services, verify the API locally and through the public route:

```sh
curl --fail http://127.0.0.1:8000/api/v1/health
curl --fail https://<public-host>/api/v1/health
```

The API exposes the health route at `/health` and `/api/v1/health`. A successful HTTP response confirms the process is serving; also check service logs and a database-backed application action to confirm database connectivity.

## Web retrieval

HTTPX reads public HTTP and HTTPS URLs by default. Backend settings can lower the
per-message URL limit (`LINK_FETCH_LIMIT=3`), per-page byte limit
(`LINK_MAX_RESPONSE_BYTES=524288`), extracted character limit
(`LINK_MAX_TEXT_CHARS=6000`), and redirect limit (`LINK_MAX_REDIRECTS=3`).
`LINK_TIMEOUT_SECONDS=6` controls the request deadline and the additional browser
fallback deadline. The image extractor retains its own limits.

To enable optional JavaScript rendering on Linux, install the extra and Chromium
from the API directory using its virtual environment:

```sh
.venv/bin/pip install '.[browser]'
.venv/bin/python -m playwright install chromium
```

The service user must have access to the installed Chromium and its OS libraries.
The host must allow bubblewrap network namespaces and Chromium sandboxing.
Set `LINK_BROWSER_ENABLED=true` and restart the API. Set it to `false` to disable
the fallback. The renderer runs with an isolated network namespace. Only bounded
same-origin script and data GET requests can reach the network through the
validated HTTPX fetcher. Access-denied, login and challenge responses are reported
without trying to bypass them. Sites that need cross-origin resources or browser
navigation may remain unreadable.
