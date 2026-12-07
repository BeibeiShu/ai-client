# AI Client API

Run these commands from the repository root in Bash. Setup requires
Python 3.12 with venv support and a local PostgreSQL server.

```sh
cd apps/api
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
```

Set `DATABASE_URL` in `apps/api/.env` to the local `aiclient` database and
`TEST_DATABASE_URL` to the local `aiclient_test` database. Use
`postgresql+psycopg://` URLs. Start with an empty `aiclient_test` schema.
The database roles must be able to install `pg_trgm` in their respective
databases.

From `apps/api`, with the virtual environment active, run the migration round
trip on the development database. Downgrading to base drops application tables
and their data.

```sh
env -u DATABASE_URL alembic upgrade head
env -u DATABASE_URL alembic downgrade base
env -u DATABASE_URL alembic upgrade head
```

Run the integration test against `aiclient_test` and check lint.

```sh
pytest
ruff check .
```

The test applies the migration, checks the tables and trigram indexes, and
removes the migrated tables. PostgreSQL retains the `pg_trgm` extension.
