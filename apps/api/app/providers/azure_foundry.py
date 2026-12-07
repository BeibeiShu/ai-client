import json
import math
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

from .base import CredentialResolver, ProviderAdapter, ProviderConfig
from .capabilities import get_builtin_capabilities
from .errors import ProviderError, ProviderErrorCode
from .types import (
    ChatRequest,
    ChatResponse,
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
            "model": request.model,
            "input": items,
            "store": False,
            "stream": stream,
        }
        if request.system_prompt is not None:
            body["instructions"] = request.system_prompt
        if request.max_output_tokens is not None:
            body["max_output_tokens"] = request.max_output_tokens
        # Reasoning deployments do not receive sampling controls.
        if capabilities.reasoning:
            if request.reasoning_effort is not None:
                body["reasoning"] = {
                    "effort": request.reasoning_effort,
                    "summary": "auto",
                }
        else:
            for key in ("temperature", "top_p"):
                value = getattr(request, key)
                if value is not None:
                    body[key] = value
        if capabilities.tools and request.tools is not None:
            body["tools"] = [
                {"type": "function", **tool.model_dump()} for tool in request.tools
            ]
        return body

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
            async with self._client() as client:
                response = await client.post(
                    "responses", json=self._request_body(request, stream=False)
                )
                error = await self._http_error(response)
                if error is not None:
                    raise error
                result = response.json()
            if result.get("status") == "failed":
                raise _response_error(result.get("error") or {})
            finish_reason = _finish_reason(result)
            if (
                result.get("status") == "incomplete"
                and finish_reason == FinishReason.STOP
            ):
                raise _response_error(result.get("incomplete_details") or {})
            content: list[ContentPart] = []
            for item in result.get("output", []):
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
        calls: dict[str, str] = {}
        tool_called = False
        try:
            if not self.get_capabilities(request.model).streaming:
                raise ProviderError(
                    ProviderErrorCode.INVALID_REQUEST, "Streaming is unsupported"
                )
            async with (
                self._client() as client,
                client.stream(
                    "POST", "responses", json=self._request_body(request, stream=True)
                ) as response,
            ):
                error = await self._http_error(response)
                if error is not None:
                    yield ErrorEvent(error=error)
                    return
                async for event, payload in _sse(response):
                    if event == "response.created":
                        yield MessageStart()
                    elif event == "response.output_text.delta":
                        yield TextDelta(delta=payload["delta"])
                    elif event == "response.reasoning_summary_text.delta":
                        yield ReasoningSummaryDelta(delta=payload["delta"])
                    elif event in (
                        "response.output_item.added",
                        "response.output_item.done",
                    ):
                        item = payload["item"]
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
                        yield MessageEnd(
                            finish_reason=_finish_reason(result, tool_called)
                        )
                        return
                    elif event in ("response.failed", "response.incomplete", "error"):
                        result = payload.get("response") or payload
                        details = (
                            result.get("error")
                            or result.get("incomplete_details")
                            or result
                        )
                        yield ErrorEvent(error=_response_error(details))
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
        yield ErrorEvent(
            error=ProviderError(
                error.code,
                error.message,
                error.retryable,
                error.retry_after_seconds,
                error.raw,
            )
        )
