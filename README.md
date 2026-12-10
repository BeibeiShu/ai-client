# AI Client

A personal AI client with a Next.js frontend and a FastAPI backend.

## Local development

Requirements: Python 3.12, Node.js 26, npm 11, and PostgreSQL with the `vector` and `pg_trgm` extensions available. Create a local database and enable both extensions in it. Do not use production credentials or databases for local development.

Create the API environment file and set its local database URL and any provider credentials you plan to use:

```sh
cp apps/api/.env.example apps/api/.env
```

The example lists every supported API setting. Edit `apps/api/.env` locally; keep passwords and provider keys out of Git and chat logs. `DATABASE_URL` must use the `postgresql+psycopg://` format. Configure `AZURE_FOUNDRY_BASE_URL` and the matching key and deployment settings when using Azure AI Foundry; configure the image endpoint, key, and deployment settings only when using Azure image generation. Set a strong local admin password before exposing the API beyond your machine.

Install dependencies and apply database migrations:

```sh
cd apps/api
python3.12 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/alembic upgrade head
cd ../web
npm ci
```

Start the API and frontend in separate terminals:

```sh
cd apps/api && .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

```sh
cd apps/web && npm run dev
```

The frontend uses the local API by default. For database test setup, linting, seed data, API details, and frontend configuration, see [apps/api/README.md](apps/api/README.md) and [apps/web/README.md](apps/web/README.md).

## Production deployment

> **Production setup and deployment:** follow [DEPLOYMENT.md](DEPLOYMENT.md) for server dependencies, protected configuration, database setup, build and service setup, reverse proxy, and health checks.
