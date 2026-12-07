# Working agreements for this repository

## Language
- Talk to me in Chinese (中文) in all chat replies and explanations.
- Everything inside the project must be in English: source code, code comments, docstrings, file and folder names, variable names, documentation (README, docs/), commit messages, test names, and error messages.

## Project
- Personal AI client: Next.js frontend (later), FastAPI backend in apps/api, PostgreSQL.
- Multi-provider architecture with a vendor-neutral format; provider-specific code lives only inside adapter modules.
- Do not change decided technology choices. Ask me before any major architecture decision.

## How to work
- Do one small task at a time, exactly as specified. No extra features, no extra abstractions.
- Inspect the current repo state before changing anything. Never restructure existing work unless asked.
- Keep output short (rate limits). Report: files changed, real command results, and every decision not specified in the task.

## Safety and environment
- Never read or print apps/api/.env or any secret. API keys must never appear in logs, errors, or test output.
- Tests must run against TEST_DATABASE_URL (aiclient_test), never the dev database.
- No network access is assumed. If a package is missing, stop and tell me the exact package name instead of working around it.
- Use the virtual environment at apps/api/.venv.

## Verification
- Before finishing a task, run: .venv/bin/pytest -q --tb=short and .venv/bin/ruff check . (from apps/api) and report real results.
