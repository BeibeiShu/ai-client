# AI Client API

Run these commands from the repository root in Bash. Setup requires
Python 3.12 with venv support and a local PostgreSQL server.

```sh
cd apps/api
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
```

Set `DATABASE_URL` in `apps/api/.env` to the local `aiclient` database.
Export `TEST_DATABASE_URL` in your shell for the local `aiclient_test` database. Use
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

Run the test suite against `aiclient_test` and check lint.

```sh
pytest
ruff check .
```

The migration test checks the tables and trigram indexes. The API tests apply
migrations before making requests. Both remove the migrated tables afterwards. PostgreSQL retains the `pg_trgm` extension.

## Seed and run the development server

From `apps/api`, activate the virtual environment and configure
`AZURE_FOUNDRY_BASE_URL` in the shell or `apps/api/.env`. With `DATABASE_URL`
pointing to the development database, run:

```sh
alembic upgrade head
python -m scripts.seed_dev
uvicorn app.main:app --host 0.0.0.0 --reload
```

The seed creates the default user (`dev@example.test` unless overridden by
`DEFAULT_USER_EMAIL`) and the Azure AI Foundry provider and model. The server
listens at `http://127.0.0.1:8000`.

## Streaming chat

Send a `POST /api/v1/conversations/{conversation_id}/chat` with a non-empty
`content` string. You can also pass `parent_message_id`, `model_id`, and
`reasoning_effort` (`low`, `medium`, or `high`). The response uses
`text/event-stream`.

- `message_start` provides the new `user_message_id` and `assistant_message_id`.
- `text_delta` appends assistant text.
- `reasoning_summary_delta` appends reasoning summary text.
- `usage` reports token counts.
- `message_end` reports the finish reason after the turn is saved.
- `error` reports a failed turn.
- `: ping` is a keep-alive comment sent after 15 seconds without an event.

```bash
curl -N -X POST 'http://localhost:8000/api/v1/conversations/CONVERSATION_ID/chat' \
  -H 'Content-Type: application/json' \
  -d '{"content":"Hello"}'
```
