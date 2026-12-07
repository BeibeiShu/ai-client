# Azure AI Foundry Responses adapter

The adapter follows the documented Responses API wire format. Live behavior
remains unverified.

- Confirm that the Azure endpoint ending in `/openai/v1` accepts
  `POST /responses`, authenticates with `api-key`, and resolves `model` as a
  deployment name.
- Confirm that the deployment accepts `store: false`, instructions, typed
  text and image input, function call history and results, and reasoning with
  `summary: "auto"`.
- Confirm SSE event names, tool item ID and call ID correlation, token
  accounting, and terminal events. This includes reasoning summary deltas
  and incomplete responses after reaching the output token limit.

Set `AZURE_FOUNDRY_BASE_URL` and `AZURE_FOUNDRY_API_KEY` in the environment or
`apps/api/.env`. From `apps/api`, run the manual text smoke test:

```sh
.venv/bin/python -m scripts.smoke_azure gpt-6.2-astra
```

The text smoke test exercises authentication, deployment selection, text
deltas, usage, and completion. Images, tools, reasoning summaries, and failure
events need targeted live requests to verify their wire formats.

Configure deployments in `extra_config.deployments` as strings or objects
with `name` and optional `display_name`. Timeout overrides in seconds are
`connect_timeout` (10), `read_timeout` (300), `write_timeout` (30), and
`pool_timeout` (10).

An explicit `response.incomplete` SSE event ends the stream with an
`ErrorEvent`. For non-streaming responses, max-token and filtering
incompletes map to `length` and `content_filter` finish reasons. File and
image references sent as `file_id` must already be valid provider file IDs.
Tool results send their content as the function output.
