from enum import StrEnum
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, Field, model_validator

from .errors import ProviderError


class TextPart(BaseModel):
    type: Literal["text"] = "text"
    text: str


class ImagePart(BaseModel):
    type: Literal["image"] = "image"
    file_id: str | None = None
    url: str | None = None

    @model_validator(mode="after")
    def validate_source(self) -> Self:
        if (self.file_id is None) == (self.url is None):
            raise ValueError("Provide exactly one image source")
        return self


class FilePart(BaseModel):
    type: Literal["file"] = "file"
    file_id: str


class ToolCallPart(BaseModel):
    type: Literal["tool_call"] = "tool_call"
    call_id: str
    name: str
    arguments: dict[str, Any]


class ToolResultPart(BaseModel):
    type: Literal["tool_result"] = "tool_result"
    call_id: str
    content: str
    is_error: bool = False


ContentPart = Annotated[
    TextPart | ImagePart | FilePart | ToolCallPart | ToolResultPart,
    Field(discriminator="type"),
]


class NeutralMessage(BaseModel):
    role: Literal["system", "user", "assistant", "tool"]
    content: list[ContentPart]


class ToolDefinition(BaseModel):
    name: str
    description: str
    parameters: dict[str, Any]
    strict: bool | None = None


class ChatRequest(BaseModel):
    model: str
    messages: list[NeutralMessage]
    system_prompt: str | None = None
    temperature: float | None = None
    top_p: float | None = None
    max_output_tokens: int | None = None
    reasoning_effort: Literal["low", "medium", "high"] | None = None
    tools: list[ToolDefinition] | None = None
    required_tool: str | None = None
    web_search: bool = False


class Usage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    cached_tokens: int = 0


class FinishReason(StrEnum):
    STOP = "stop"
    LENGTH = "length"
    TOOL_CALLS = "tool_calls"
    CONTENT_FILTER = "content_filter"
    ERROR = "error"
    OTHER = "other"


class ChatResponse(BaseModel):
    message: NeutralMessage
    usage: Usage
    finish_reason: FinishReason
    citations: list[dict[str, str]] = Field(default_factory=list)


class MessageStart(BaseModel):
    type: Literal["message_start"] = "message_start"


class TextDelta(BaseModel):
    type: Literal["text_delta"] = "text_delta"
    delta: str


class ReasoningSummaryDelta(BaseModel):
    type: Literal["reasoning_summary_delta"] = "reasoning_summary_delta"
    delta: str


class StatusDelta(BaseModel):
    type: Literal["status_delta"] = "status_delta"
    stage: Literal["reading_links", "thinking", "searching", "search_completed", "retrying_document"]
    label: str


class ToolCallStart(BaseModel):
    type: Literal["tool_call_start"] = "tool_call_start"
    call_id: str
    name: str


class ToolCallArgumentsDelta(BaseModel):
    type: Literal["tool_call_arguments_delta"] = "tool_call_arguments_delta"
    call_id: str
    delta: str


class ToolCallEnd(BaseModel):
    type: Literal["tool_call_end"] = "tool_call_end"
    call_id: str


class UsageEvent(BaseModel):
    type: Literal["usage"] = "usage"
    usage: Usage


class MessageEnd(BaseModel):
    type: Literal["message_end"] = "message_end"
    finish_reason: FinishReason


class CitationsEvent(BaseModel):
    type: Literal["citations"] = "citations"
    citations: list[dict[str, str]]


class ErrorEvent(BaseModel):
    type: Literal["error"] = "error"
    error: ProviderError


StreamEvent = Annotated[
    MessageStart | TextDelta | ReasoningSummaryDelta | StatusDelta | ToolCallStart
    | ToolCallArgumentsDelta | ToolCallEnd | UsageEvent | CitationsEvent | MessageEnd | ErrorEvent,
    Field(discriminator="type"),
]


class ModelCapabilities(BaseModel):
    vision: bool = False
    tools: bool = False
    reasoning: bool = False
    reasoning_efforts: list[str] = Field(default_factory=list)
    structured_output: bool = False
    streaming: bool = True
    context_window: int | None = None
    max_output_tokens: int | None = None


class ModelInfo(BaseModel):
    id: str
    display_name: str
    capabilities: ModelCapabilities
