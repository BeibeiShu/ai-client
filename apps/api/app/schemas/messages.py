from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class MessagePartRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    position: int
    type: str
    text_content: str | None
    file_id: UUID | None
    data: dict[str, Any]

    @field_validator("data")
    @classmethod
    def public_data(cls, data):
        return {key: value for key, value in data.items() if key != "_document_recipe"}


class Citation(BaseModel):
    attachment_id: UUID
    filename: str
    page_number: int | None
    chunk_index: int
    snippet: str
    score: float
    path: str | None = Field(default=None, exclude_if=lambda value: value is None)


class WebCitation(BaseModel):
    title: str
    url: str


class MessageRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    conversation_id: UUID
    parent_id: UUID | None
    sibling_ids: list[UUID]
    sibling_index: int
    sibling_count: int
    role: str
    status: str
    model_id: str | None
    model_name: str | None
    reasoning_effort: str | None
    finish_reason: str | None
    total_tokens: int | None
    estimated_nok: float | None = None
    input_tokens: int | None = None
    cached_input_tokens: int | None = None
    estimated_input_nok: float | None = None
    citations: list[Citation | WebCitation] | None = None
    created_at: datetime
    updated_at: datetime
    parts: list[MessagePartRead]
