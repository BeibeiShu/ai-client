from collections.abc import AsyncIterator

from app.providers import (
    ChatRequest,
    ChatResponse,
    FinishReason,
    MessageEnd,
    MessageStart,
    ModelCapabilities,
    ModelInfo,
    NeutralMessage,
    ProviderAdapter,
    StreamEvent,
    TextDelta,
    TextPart,
    Usage,
    UsageEvent,
    get_builtin_capabilities,
)


class FakeAdapter(ProviderAdapter):
    async def list_models(self) -> list[ModelInfo]:
        return [
            ModelInfo(
                id="fake-model",
                display_name="Fake Model",
                capabilities=self.get_capabilities("fake-model"),
            )
        ]

    async def stream_chat(self, request: ChatRequest) -> AsyncIterator[StreamEvent]:
        yield MessageStart()
        yield TextDelta(delta="Hello")
        yield UsageEvent(usage=Usage(output_tokens=1))
        yield MessageEnd(finish_reason=FinishReason.STOP)

    async def chat(self, request: ChatRequest) -> ChatResponse:
        return ChatResponse(
            message=NeutralMessage(role="assistant", content=[TextPart(text="Hello")]),
            usage=Usage(output_tokens=1),
            finish_reason=FinishReason.STOP,
        )

    def get_capabilities(self, model_id: str) -> ModelCapabilities:
        return get_builtin_capabilities(model_id)
