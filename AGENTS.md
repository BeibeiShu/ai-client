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
When GPT-6.3 Astra is the main model, use it primarily to understand the request, plan, assign work, coordinate dependencies, and review the final result.

Minimize expected total cost, including repeated context and rework. Answer trivial requests directly when delegation would cost more. Default to Luna for searches, summaries, code reading, documentation, routine implementation, small bug fixes, test writing, debugging and verification. Let Luna complete and verify each scoped task. Prefer DeepSeek V4 Pro (ds-pro) for moderately complex backend logic, multi-file changes, independent analysis and Luna blockers. Reserve Sol for difficult debugging, complex refactors or issues that cheaper workers cannot reliably handle. Route directly by difficulty, avoid mandatory retries, and pass only unresolved work and existing findings. Skip routine Sol reviews.

Delegate with the smallest sufficient context and request concise deliverables. Use a single worker by default. Pair Sol and Luna only when independent work requires Sol expertise and pairing is expected to reduce total cost. Avoid redundant parallel requests. Escalate to Astra for high-impact decisions, integration, and work cheaper workers cannot complete reliably.

Workers should execute their assigned scope directly and avoid recursive delegation unless explicitly requested. Use the named agents when available. Existing CLI profiles are sol, luna, and ds-pro.

When using DeepSeek, use only DeepSeek V4 Pro (`ds-pro`).

Keep reads and output short to limit TPM usage.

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

### Required deployment acceptance checks
- Default to Luna for routine deployment and verification. Astra reviews the evidence and makes the final release assessment. Apply the same checks regardless of who deploys.
- Before deployment, review the release diff for code, schema, configuration, seed data and existing database records. List each affected feature and its expected behavior. Identify any production data updates needed separately from schema migrations. Never assume development seeds update production or run development seeds against production.
- After deployment, verify each affected feature against the live application. Compare local and production model lists through the application, including enabled models, exact order, capabilities and reasoning effort choices. Check for duplicate sort values and reconcile discrepancies against the intended release.
- In a browser, verify the production model selector and exercise each changed user-facing workflow. Record observed results. A successful build or HTTP 200 alone cannot establish feature correctness.
- Report each check as passed, failed or unverified with concise evidence. Explain any blocked checks. Recheck after fixes. Declare deployment complete only after all required checks pass and Astra reviews the results.

## Strict Anti-Rate-Limit Execution Rules
- Batch shell commands with `&&` or `;` into ONE tool call whenever possible instead of calling tools step-by-step.
- Never run full `pytest`, `npm run build`, or multi-file `rg`/`sed` inside the same turn as code edits—split into "edit turn" and "verify turn".
- Always pipe test/lint/build output to `/tmp/*.log` and print at most 3 summary lines (e.g., `tail -n 3 /tmp/test.log`).
- Keep final replies under 4 bullet lines with zero code snippets.

## Rendering, Sandbox, and Medium Deployment Notes

- **Mermaid Render IDs (`apps/web/src/components/chat/message.tsx`):** Always generate CSS-safe Mermaid render IDs via React `useId()` rather than raw filenames or node labels containing `.` (dots), which Mermaid can parse as CSS class selectors and fail to resolve target containers.
- **Document Isolation & Sandbox (`bubblewrap` + AppArmor):** Isolated document workers rely on `bwrap` (`/usr/bin/bwrap`) and read-only `/etc/libreoffice` mounts where applicable. When provisioning or troubleshooting hosts (such as `azure-aiclient` / Medium at `131.163.96.215:/opt/ai-client`), verify `bubblewrap` is installed and has a dedicated AppArmor rule allowing sandboxed child execution so isolated generation does not fail or time out.
- **Medium Preview & Font Dependencies:** Keep `libreoffice-impress`, `libreoffice-writer`, `libreoffice-calc`, and `fonts-noto-cjk` installed on Medium (`soffice --headless --version` available) for multi-page Office rendering and CJK font coverage, while preserving remote `apps/api/.env`, `apps/api/data/`, `apps/api/storage/`, and `apps/web/.env.production.local` during deployments.
