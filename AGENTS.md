# Working agreements for this repository

## Language
- Talk to me in Chinese in all chat replies and explanations.
- Use Arabic numerals (0–9) when writing numbers in Chinese replies and explanations.
- Everything inside the project must be in English: source code, code comments, docstrings, file and folder names, variable names, documentation (README, docs/), commit messages, test names, error messages, and sub-agent task prompts. Never add Chinese text to the repository.

## Project
- Personal AI client: Next.js frontend in `apps/web`, FastAPI backend in `apps/api`, PostgreSQL.
- Multi-provider architecture with a vendor-neutral format; provider-specific code lives only inside adapter modules.
- Do not change decided technology choices. Ask me before any major architecture decision.

## Orchestration & Low-TPM Policy
- `sol` is the sole user-facing orchestrator and handles overall coordination, planning, core code edits, complex multi-file logic, and verification directly.
- `sol` proactively delegates read-only code investigation, log summaries, test log filtering, and staged file safety checks to `luna` (`~/.codex/luna.config.toml`, `gpt-6-luna`) in parallel with independent work or in a separate phase via `codex -p luna --config 'approval_policy="never"' exec --sandbox read-only -C /home/beibei/ai-client "<English prompt>"`. `luna` must return conclusions only, in English, in at most five lines, with no code or long logs. `sol` must not reread files that luna has already checked and must retain responsibility for overall verification.
- Split independent read-only work into focused `luna` assignments for code mapping, sanitized incident diagnosis, test design, log filtering, and final review as applicable. Start those assignments alongside independent work. Give each assignment a narrow scope and output limit. Reuse its conclusions and open only the lines needed to implement or verify a change. Run separate assignments in phases when they depend on earlier findings or would exceed the available TPM budget.
- Before multi-turn work, `sol` reminds the user to start a fresh session to manage context size.
- Keep `ds-pro` (`~/.codex/ds-pro.config.toml`) and `ds-flash` (`~/.codex/ds-flash.config.toml`) as future backups; do not delegate to them by default unless explicitly requested.
- Default to the `sol` workflow and strictly limit reads and output on every turn to avoid TPM rate limits. Prefer `rg` and read only targeted line ranges (`sed -n`), never dump full files or verbose logs, and redirect test/build output to `/tmp/*.log` (e.g., `pytest -q | tail -n 5`, `npm run build >/tmp/build.log 2>&1 && echo OK || tail -n 12 /tmp/build.log`).

## How to work
- Present a concise plan before new features or edits and wait for confirmation unless the user has already authorized the edits; never output long application source blocks in chat.
- Do one small task at a time, exactly as specified. No extra features, no extra abstractions.
- Inspect the current repo state before changing anything. Never restructure existing work unless asked.
- Keep output short (rate limits). Report: files changed, real command results, and every decision not specified in the task.

## Safety and environment
- Never read or print `apps/api/.env` or any secret. API keys must never appear in logs, errors, or test output.
- Never bypass anti-bot controls. Keep comments in English and avoid unrelated refactors.
- Database tests must use an isolated, initially empty `aiclient_test` database via `TEST_DATABASE_URL`, never development data.
- No network access is assumed. If a package is missing, stop and tell me the exact package name instead of working around it.
- Use the virtual environment at `apps/api/.venv`.

## Verification & Local-First Workflow
- Before finishing a task, run the applicable lint and tests, fixing scoped failures before proceeding. Broader backend and frontend checks and local service restarts apply only when requested or relevant to the task; honor explicit task limits.

## Production Deployment (`azure-aiclient`)
- Only deploy to Medium (`azure-aiclient:/opt/ai-client`) after explicit user confirmation.
- Sync code via `rsync` to `azure-aiclient:/opt/ai-client/` while excluding `.git`, `.venv`, `node_modules`, `.next`, and caches, and strictly preserving remote `apps/api/.env`, `apps/api/data/`, `apps/api/storage/`, and `apps/web/.env.production.local`.
- On `azure-aiclient`, run `.venv/bin/pip install -q .` and `.venv/bin/alembic upgrade head` in `/opt/ai-client/apps/api`, and `NEXT_PUBLIC_API_BASE_URL=https://ai.uitrobot.com npm run build` in `/opt/ai-client/apps/web`.
- Restart `ai-client-api` and `ai-client-web`, then verify `https://ai.uitrobot.com/api/v1/health` returns HTTP 200.

## Strict Anti-Rate-Limit Execution Rules
- Batch shell commands with `&&` or `;` into ONE tool call whenever possible instead of calling tools step-by-step.
- Never run full `pytest`, `npm run build`, or multi-file `rg`/`sed` inside the same turn as code edits—split into "edit turn" and "verify turn".
- Always pipe test/lint/build output to `/tmp/*.log` and print at most 3 summary lines (e.g., `tail -n 3 /tmp/test.log`).
- Keep final replies under 4 bullet lines with zero code snippets.

## Rendering, Sandbox, and Medium Deployment Notes

- **Mermaid Render IDs (`apps/web/src/components/chat/message.tsx`):** Always generate CSS-safe Mermaid render IDs via React `useId()` rather than raw filenames or node labels containing `.` (dots), which Mermaid can parse as CSS class selectors and fail to resolve target containers.
- **Document Isolation & Sandbox (`bubblewrap` + AppArmor):** Isolated document workers rely on `bwrap` (`/usr/bin/bwrap`) and read-only `/etc/libreoffice` mounts where applicable. When provisioning or troubleshooting hosts (such as `azure-aiclient` / Medium at `131.163.96.215:/opt/ai-client`), verify `bubblewrap` is installed and has a dedicated AppArmor rule allowing sandboxed child execution so isolated generation does not fail or time out.
- **Medium Preview & Font Dependencies:** Keep `libreoffice-impress`, `libreoffice-writer`, `libreoffice-calc`, and `fonts-noto-cjk` installed on Medium (`soffice --headless --version` available) for multi-page Office rendering and CJK font coverage, while preserving remote `apps/api/.env`, `apps/api/data/`, `apps/api/storage/`, and `apps/web/.env.production.local` during deployments.
