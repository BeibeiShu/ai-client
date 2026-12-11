import json
import math
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from time import monotonic
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.core.chat_timing import log_timing

from .base import CredentialResolver, ProviderAdapter, ProviderConfig
from .capabilities import get_builtin_capabilities
from .errors import ProviderError, ProviderErrorCode
from .types import (
    ChatRequest,
    ChatResponse,
    CitationsEvent,
    ContentPart,
    ErrorEvent,
    FilePart,
    FinishReason,
    ImagePart,
    MessageEnd,
    MessageStart,
    ModelCapabilities,
    ModelInfo,
    NeutralMessage,
    ReasoningSummaryDelta,
    StatusDelta,
    StreamEvent,
    TextDelta,
    TextPart,
    ToolCallArgumentsDelta,
    ToolCallEnd,
    ToolCallPart,
    ToolCallStart,
    ToolResultPart,
    Usage,
    UsageEvent,
)

_WEB_SEARCH_HOST = "uit-openai.services.ai.azure.com"

_PAYLOAD_ERRORS = {
    ProviderErrorCode.CONTEXT_LENGTH: "The deployment context limit was exceeded",
    ProviderErrorCode.CONTENT_FILTER: "The provider filtered the request or response",
    ProviderErrorCode.RATE_LIMIT: "The provider rate limit was reached",
    ProviderErrorCode.SERVER: "The provider returned a server error",
}


def _retry_after(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        seconds = float(value)
    except ValueError:
        try:
            date = parsedate_to_datetime(value)
            seconds = (date - datetime.now(UTC)).total_seconds()
        except (ValueError, TypeError, OverflowError):
            return None
    return max(0, seconds) if math.isfinite(seconds) else None


def _response_error(
    details: dict[str, Any], status: int | None = None
) -> ProviderError:
    wording = " ".join(
        str(details.get(key, "")) for key in ("code", "message", "reason")
    ).lower()
    retryable = False
    if status in (401, 403):
        code, message = ProviderErrorCode.AUTH, "The provider rejected authentication"
    elif status == 429 or (status is None and "rate_limit" in wording):
        code, retryable = ProviderErrorCode.RATE_LIMIT, True
        message = _PAYLOAD_ERRORS[code]
    elif (status is not None and status >= 500) or (
        status is None and "server_error" in wording
    ):
        code, retryable = ProviderErrorCode.SERVER, True
        message = _PAYLOAD_ERRORS[code]
    elif status in (None, 400) and any(
        term in wording
        for term in (
            "context_length",
            "context length",
            "context window",
            "too many tokens",
        )
    ):
        code = ProviderErrorCode.CONTEXT_LENGTH
        message = _PAYLOAD_ERRORS[code]
    elif status in (None, 400) and any(
        term in wording
        for term in (
            "content_filter",
            "content filter",
            "content policy",
            "responsibleaipolicyviolation",
        )
    ):
        code = ProviderErrorCode.CONTENT_FILTER
        message = _PAYLOAD_ERRORS[code]
    elif status is None and details.get("reason") == "max_output_tokens":
        code, message = (
            ProviderErrorCode.UNKNOWN,
            "The provider reached the output token limit",
        )
    elif status is not None and 400 <= status < 500:
        code, message = (
            ProviderErrorCode.INVALID_REQUEST,
            "The provider rejected the request",
        )
    else:
        code, message = (
            ProviderErrorCode.UNKNOWN,
            "The provider did not complete the response",
        )
    return ProviderError(
        code, message, retryable=retryable, raw={"status_code": status}
    )


def _usage(response: dict[str, Any]) -> Usage:
    usage = response.get("usage") or {}
    return Usage(
        input_tokens=usage.get("input_tokens", 0),
        output_tokens=usage.get("output_tokens", 0),
        reasoning_tokens=(usage.get("output_tokens_details") or {}).get(
            "reasoning_tokens", 0
        ),
        cached_tokens=(usage.get("input_tokens_details") or {}).get("cached_tokens", 0),
    )


def _url_citations(response: dict[str, Any]) -> list[dict[str, str]]:
    citations, seen = [], set()
    for item in response.get("output", []):
        if item.get("type") != "message":
            continue
        for part in item.get("content", []):
            if part.get("type") != "output_text":
                continue
            for annotation in part.get("annotations") or ():
                if annotation.get("type") != "url_citation":
                    continue
                url, title = annotation.get("url"), annotation.get("title")
                if (
                    not isinstance(url, str)
                    or url in seen
                    or any(char.isspace() or ord(char) < 32 for char in url)
                ):
                    continue
                try:
                    parsed = urlsplit(url)
                    if parsed.scheme not in ("http", "https") or not parsed.hostname:
                        continue
                except ValueError:
                    continue
                seen.add(url)
                display_title = title.strip() if isinstance(title, str) and title.strip() else parsed.hostname
                citations.append({"title": display_title, "url": url})
    return citations


def _finish_reason(response: dict[str, Any], tool_called: bool = False) -> FinishReason:
    reason = (response.get("incomplete_details") or {}).get("reason")
    if reason == "max_output_tokens":
        return FinishReason.LENGTH
    if reason == "content_filter":
        return FinishReason.CONTENT_FILTER
    if tool_called or any(
        item["type"] == "function_call" for item in response.get("output", [])
    ):
        return FinishReason.TOOL_CALLS
    return FinishReason.STOP


def _client_error(exc: Exception) -> ProviderError:
    if isinstance(exc, ProviderError):
        return exc
    if isinstance(exc, httpx.TimeoutException):
        return ProviderError(
            ProviderErrorCode.TIMEOUT, "The provider request timed out", True
        )
    if isinstance(exc, httpx.TransportError):
        return ProviderError(
            ProviderErrorCode.NETWORK, "The provider connection failed", True
        )
    return ProviderError(
        ProviderErrorCode.UNKNOWN, "The provider returned an invalid response"
    )


async def _sse(response: httpx.Response) -> AsyncIterator[tuple[str, dict[str, Any]]]:
    event = ""
    data: list[str] = []
    async for line in response.aiter_lines():
        if not line:
            if data:
                payload = "\n".join(data)
                if payload == "[DONE]":
                    return
                parsed = json.loads(payload)
                if isinstance(parsed, dict):
                    yield event or parsed.get("type", ""), parsed
            event = ""
            data.clear()
            continue
        field, _, value = line.partition(":")
        value = value.removeprefix(" ")
        if field == "event":
            event = value
        elif field == "data":
            data.append(value)


class AzureFoundryAdapter(ProviderAdapter):
    type_name = "azure_foundry"

    def __init__(
        self,
        config: ProviderConfig,
        credential_resolver: CredentialResolver,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        super().__init__(config, credential_resolver)
        self._transport = transport
        self.search_queries: list[str] = []

    def get_capabilities(self, model_id: str) -> ModelCapabilities:
        return get_builtin_capabilities(model_id)

    async def list_models(self) -> list[ModelInfo]:
        models = []
        for deployment in self.config.extra_config.get("deployments", []):
            name = deployment if isinstance(deployment, str) else deployment["name"]
            display_name = (
                name
                if isinstance(deployment, str)
                else deployment.get("display_name", name)
            )
            models.append(
                ModelInfo(
                    id=name,
                    display_name=display_name,
                    capabilities=self.get_capabilities(name),
                )
            )
        return models

    async def embed(self, deployment: str, texts: list[str]) -> list[list[float]]:
        vectors = []
        try:
            async with self._client() as client:
                for start in range(0, len(texts), 64):
                    batch = texts[start:start + 64]
                    response = await client.post("embeddings", json={
                        "model": deployment, "input": batch, "encoding_format": "float",
                    })
                    error = await self._http_error(response)
                    if error is not None:
                        raise error
                    rows = sorted(response.json()["data"], key=lambda row: row["index"])
                    if [row["index"] for row in rows] != list(range(len(batch))):
                        raise ValueError("Invalid embedding indices")
                    for row in rows:
                        vector = row["embedding"]
                        if (
                            len(vector) != 1536
                            or any(type(value) not in (float, int) or not math.isfinite(value) for value in vector)
                            or not any(vector)
                        ):
                            raise ValueError("Invalid embedding vector")
                        vectors.append(vector)
        except (httpx.HTTPError, httpx.InvalidURL, KeyError, TypeError, ValueError, OverflowError):
            raise ProviderError(ProviderErrorCode.UNKNOWN, "The embedding request failed.") from None
        return vectors

    def _request_body(self, request: ChatRequest, *, stream: bool) -> dict[str, Any]:
        capabilities = self.get_capabilities(request.model)
        items = []
        for message in request.messages:
            content = []
            for part in message.content:
                if isinstance(part, TextPart):
                    kind = (
                        "output_text" if message.role == "assistant" else "input_text"
                    )
                    content.append({"type": kind, "text": part.text})
                elif isinstance(part, ImagePart) and capabilities.vision:
                    source = (
                        {"image_url": part.url}
                        if part.url
                        else {"file_id": part.file_id}
                    )
                    content.append({"type": "input_image", "detail": "auto", **source})
                elif isinstance(part, FilePart):
                    content.append({"type": "input_file", "file_id": part.file_id})
                elif (
                    isinstance(part, (ToolCallPart, ToolResultPart))
                    and capabilities.tools
                ):
                    if content:
                        items.append({"role": message.role, "content": content})
                        content = []
                    if isinstance(part, ToolCallPart):
                        items.append(
                            {
                                "type": "function_call",
                                "call_id": part.call_id,
                                "name": part.name,
                                "arguments": json.dumps(part.arguments),
                            }
                        )
                    else:
                        items.append(
                            {
                                "type": "function_call_output",
                                "call_id": part.call_id,
                                "output": part.content,
                            }
                        )
            if content:
                items.append({"role": message.role, "content": content})
        body: dict[str, Any] = {
            # The application model ID is stable across Azure deployment renames.
            "model": "gpt-6-luna" if request.model == "gpt-6.2-luna" else request.model,
            "input": items,
            "store": False,
            "stream": stream,
        }
        if request.system_prompt is not None:
            body["instructions"] = request.system_prompt
        if request.max_output_tokens is not None:
            body["max_output_tokens"] = request.max_output_tokens
        if (stream and capabilities.reasoning) or (
            request.reasoning_effort is not None and (stream or capabilities.reasoning)
        ):
            body["reasoning"] = {"summary": "auto"}
            if request.reasoning_effort is not None:
                body["reasoning"]["effort"] = request.reasoning_effort
        # Reasoning deployments do not receive sampling controls.
        if not capabilities.reasoning and "reasoning" not in body:
            for key in ("temperature", "top_p"):
                value = getattr(request, key)
                if value is not None:
                    body[key] = value
        if capabilities.tools and request.tools is not None:
            body["tools"] = [
                {"type": "function", **tool.model_dump(exclude_none=True)} for tool in request.tools
            ]
            if request.required_tool is not None:
                body["tool_choice"] = {"type": "function", "name": request.required_tool}
        endpoint = urlsplit(self.config.base_url or "")
        if (
            capabilities.tools and request.web_search and endpoint.scheme == "https"
            and endpoint.hostname == _WEB_SEARCH_HOST
            and "/".join(filter(None, endpoint.path.lower().split("/"))) == "openai/v1"
        ):
            tool = {"type": "web_search_preview"}
            size = self.config.extra_config.get("search_context_size", "medium")
            if size in ("low", "medium", "high"):
                tool["search_context_size"] = size
            body.setdefault("tools", []).append(tool)
        return body

    def _capture_search_query(self, item: dict[str, Any], credential: str) -> None:
        # Opt-in diagnostics held in memory. Queries are never logged or persisted.
        if self.config.extra_config.get("debug_search_queries") is not True or item.get("type") != "web_search_call":
            return
        action = item.get("action")
        if not isinstance(action, dict):
            return
        queries = action.get("queries")
        if not isinstance(queries, list):
            queries = [action.get("query")]
        for query in queries:
            if not isinstance(query, str) or not query.strip() or (credential and credential in query):
                continue
            if re.search(r"://|[?=&@]|\b(?:bearer|password|api[ _-]?key|token)\b|[\w-]{24,}", query, re.IGNORECASE):
                continue
            if len(query) <= 256 and query not in self.search_queries and len(self.search_queries) < 20:
                self.search_queries.append(query)

    @asynccontextmanager
    async def _responses(
        self, client: httpx.AsyncClient, request: ChatRequest, *, stream: bool,
    ) -> AsyncIterator[httpx.Response]:
        body = self._request_body(request, stream=stream)
        search = next((tool for tool in body.get("tools", ()) if "search_context_size" in tool), None)
        while True:
            async with client.stream("POST", "responses", json=body) as response:
                reasoning = body.get("reasoning", {})
                if response.status_code == 400 and (search or "summary" in reasoning):
                    await response.aread()
                    try:
                        details = response.json().get("error", {})
                    except (ValueError, AttributeError):
                        details = {}
                    if not isinstance(details, dict):
                        details = {}
                    message = str(details.get("message", "")).lower()
                    parameter = str(details.get("param", "")).lower()
                    unsupported = details.get("code") in ("unsupported_parameter", "unknown_parameter") or any(
                        phrase in message for phrase in (
                            "not supported", "unsupported", "unknown parameter", "unknown field", "unrecognized",
                        )
                    )
                    if unsupported:
                        if search and (parameter.endswith("search_context_size") or "search_context_size" in message):
                            del search["search_context_size"]
                            search = None
                            continue
                        if "summary" in reasoning and (
                            parameter in ("reasoning.summary", "reasoning[summary]", "summary")
                            or "reasoning.summary" in message or "reasoning summary" in message
                        ):
                            del reasoning["summary"]
                            if not reasoning:
                                del body["reasoning"]
                            continue
                yield response
                return

    def _client(self) -> httpx.AsyncClient:
        if not self.config.base_url:
            raise ProviderError(
                ProviderErrorCode.INVALID_REQUEST, "Provider base URL is missing"
            )
        if not self.config.credential_ref:
            raise ProviderError(
                ProviderErrorCode.AUTH, "Provider credential is missing"
            )
        try:
            key = self.credential_resolver.resolve(self.config.credential_ref)
        except Exception:  # noqa: BLE001 — Resolver failures may contain credentials.
            raise ProviderError(
                ProviderErrorCode.AUTH, "Provider credential could not be resolved"
            ) from None
        options = self.config.extra_config
        return httpx.AsyncClient(
            base_url=self.config.base_url.rstrip("/") + "/",
            headers={"api-key": key},
            timeout=httpx.Timeout(
                options.get("read_timeout", 300.0),
                connect=options.get("connect_timeout", 10.0),
                write=options.get("write_timeout", 30.0),
                pool=options.get("pool_timeout", 10.0),
            ),
            transport=self._transport,
            trust_env=False,
        )

    @staticmethod
    async def _http_error(response: httpx.Response) -> ProviderError | None:
        if response.is_success:
            return None
        await response.aread()
        try:
            details = response.json()
        except ValueError:
            details = {"message": response.text}
        if isinstance(details, dict):
            nested = details.get("error", details)
            details = nested if isinstance(nested, dict) else {"message": nested}
        else:
            details = {}
        error = _response_error(details, response.status_code)
        if response.status_code == 429:
            error = ProviderError(
                error.code,
                error.message,
                error.retryable,
                _retry_after(response.headers.get("retry-after")),
                error.raw,
            )
        return error

    async def chat(self, request: ChatRequest) -> ChatResponse:
        try:
            self.search_queries.clear()
            async with self._client() as client, self._responses(client, request, stream=False) as response:
                await response.aread()
                error = await self._http_error(response)
                result = response.json() if error is None else {}
            if error is not None:
                raise error
            if result.get("status") == "failed":
                raise _response_error(result.get("error") or {})
            finish_reason = _finish_reason(result)
            if (
                result.get("status") == "incomplete"
                and finish_reason == FinishReason.STOP
            ):
                raise _response_error(result.get("incomplete_details") or {})
            content: list[ContentPart] = []
            citations = _url_citations(result)
            for item in result.get("output", []):
                self._capture_search_query(item, client.headers["api-key"])
                if item["type"] == "message":
                    content.extend(
                        TextPart(text=part["text"])
                        for part in item["content"]
                        if part["type"] == "output_text"
                    )
                elif item["type"] == "function_call":
                    content.append(
                        ToolCallPart(
                            call_id=item["call_id"],
                            name=item["name"],
                            arguments=json.loads(item["arguments"]),
                        )
                    )
            return ChatResponse(
                message=NeutralMessage(role="assistant", content=content),
                usage=_usage(result),
                finish_reason=finish_reason,
                citations=citations,
            )
        except (
            ProviderError,
            httpx.HTTPError,
            httpx.InvalidURL,
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
        ) as exc:
            error = _client_error(exc)
        # Raise a fresh public error outside the handler to discard vendor exception context.
        raise ProviderError(
            error.code,
            error.message,
            error.retryable,
            error.retry_after_seconds,
            error.raw,
        )

    async def stream_chat(self, request: ChatRequest) -> AsyncIterator[StreamEvent]:
        search_starts: dict[str, float] = {}
        search_finished: tuple[str, float] | None = None
        started = monotonic()
        timing_model = {"model": request.model, "profile": request.reasoning_effort}
        first_event_seen = False
        first_text_seen = False
        calls: dict[str, str] = {}
        tool_called = False
        annotations: list[dict[str, Any]] = []
        self.search_queries.clear()
        try:
            if not self.get_capabilities(request.model).streaming:
                raise ProviderError(
                    ProviderErrorCode.INVALID_REQUEST, "Streaming is unsupported"
                )
            async with (
                self._client() as client,
                self._responses(client, request, stream=True) as response,
            ):
                error = await self._http_error(response)
                if error is not None:
                    log_timing(
                        "upstream_http", started, outcome="error", error_type="http",
                        status_code=response.status_code, error_code=error.code.value, **timing_model,
                    )
                    yield ErrorEvent(error=error)
                    return
                async for event, payload in _sse(response):
                    if not first_event_seen:
                        first_event_seen = True
                        log_timing("first_upstream_event_ms", started, **timing_model)
                    if event == "response.created":
                        yield MessageStart()
                    elif event == "response.output_text.delta":
                        if not first_text_seen and payload["delta"].strip():
                            first_text_seen = True
                            if search_finished is not None:
                                call_id, finished = search_finished
                                log_timing("search_to_first_text", finished, call_id=call_id)
                        yield TextDelta(delta=payload["delta"])
                    elif event == "response.reasoning_summary_text.delta":
                        yield ReasoningSummaryDelta(delta=payload["delta"])
                    elif event in ("response.web_search_call.in_progress", "response.web_search_call.searching"):
                        call_id = payload.get("item_id")
                        if isinstance(call_id, str):
                            search_starts.setdefault(call_id, monotonic())
                        yield StatusDelta(stage="searching", label="Searching the public web…")
                    elif event == "response.web_search_call.completed":
                        call_id = payload.get("item_id")
                        if isinstance(call_id, str) and (started := search_starts.pop(call_id, None)) is not None:
                            finished = monotonic()
                            search_finished = (call_id, finished)
                            log_timing("web_search", started, call_id=call_id, ended=finished)
                        yield StatusDelta(stage="search_completed", label="Web search completed. Thinking…")
                    elif event == "response.output_text.annotation.added":
                        annotations.append(payload["annotation"])
                    elif event in (
                        "response.output_item.added",
                        "response.output_item.done",
                    ):
                        item = payload["item"]
                        if event.endswith(".done"):
                            self._capture_search_query(item, client.headers["api-key"])
                            if item["type"] == "message":
                                for part in item.get("content", []):
                                    if part.get("type") == "output_text":
                                        annotations.extend(part.get("annotations") or ())
                        if item["type"] != "function_call":
                            continue
                        call_id = item["call_id"]
                        if event.endswith(".added"):
                            calls[item["id"]] = call_id
                            tool_called = True
                            yield ToolCallStart(call_id=call_id, name=item["name"])
                        else:
                            yield ToolCallEnd(call_id=call_id)
                    elif event == "response.function_call_arguments.delta":
                        yield ToolCallArgumentsDelta(
                            call_id=calls[payload["item_id"]], delta=payload["delta"]
                        )
                    elif event == "response.completed":
                        result = payload["response"]
                        yield UsageEvent(usage=_usage(result))
                        for item in result.get("output", []):
                            self._capture_search_query(item, client.headers["api-key"])
                        citation_output = [*result.get("output", []), {
                            "type": "message", "content": [{"type": "output_text", "annotations": annotations}],
                        }]
                        citations = _url_citations({"output": citation_output})
                        if citations:
                            yield CitationsEvent(citations=citations)
                        yield MessageEnd(
                            finish_reason=_finish_reason(result, tool_called)
                        )
                        return
                    elif event in ("response.failed", "response.incomplete", "error"):
                        result = payload.get("response") or payload
                        if result.get("usage") is not None:
                            yield UsageEvent(usage=_usage(result))
                        details = (
                            result.get("error")
                            or result.get("incomplete_details")
                            or result
                        )
                        error = _response_error(details)
                        log_timing(
                            "upstream_sse", started, outcome="error", error_type=event,
                            status_code=response.status_code, error_code=error.code.value, **timing_model,
                        )
                        yield ErrorEvent(error=error)
                        return
            raise ProviderError(
                ProviderErrorCode.NETWORK,
                "The provider stream ended before completion",
                True,
            )
        except (
            ProviderError,
            httpx.HTTPError,
            httpx.InvalidURL,
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
        ) as exc:
            error = _client_error(exc)
            log_timing(
                "upstream_stream", started, outcome="error", error_type="exception",
                exception_class=type(exc).__name__, error_code=error.code.value,
                status_code=exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None,
                **timing_model,
            )
        yield ErrorEvent(
            error=ProviderError(
                error.code,
                error.message,
                error.retryable,
                error.retry_after_seconds,
                error.raw,
            )
        )
