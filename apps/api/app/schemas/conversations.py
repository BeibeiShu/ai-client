from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, field_validator

from .messages import MessageRead


class ConversationCreate(BaseModel):
    title: str | None = None
    default_model_id: UUID | None = None
    system_prompt: str | None = None
    project_id: UUID | None = None

    @field_validator("system_prompt")
    @classmethod
    def normalize_system_prompt(cls, value: str | None) -> str | None:
        return value if value and value.strip() else None


class ConversationUpdate(BaseModel):
    title: str | None = None
    default_model_id: UUID | None = None
    system_prompt: str | None = None
    project_id: UUID | None = None
    is_pinned: bool | None = None
    is_archived: bool | None = None

    @field_validator("system_prompt")
    @classmethod
    def normalize_system_prompt(cls, value: str | None) -> str | None:
        return value if value and value.strip() else None

    @field_validator("title", "is_pinned", "is_archived")
    @classmethod
    def reject_null(cls, value: str | bool | None) -> str | bool:
        if value is None:
            raise ValueError("This field cannot be null")
        return value


class ConversationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    title: str
    title_source: Literal["auto", "manual"]
    default_model_id: UUID | None
    system_prompt: str | None
    reasoning_effort: str | None
    active_leaf_message_id: UUID | None
    current_leaf_message_id: UUID | None
    is_pinned: bool
    is_archived: bool
    project_id: UUID | None
    created_at: datetime
    updated_at: datetime


class ConversationDetail(ConversationRead):
    messages: list[MessageRead]


class ConversationPage(BaseModel):
    items: list[ConversationRead]
    next_cursor: str | None = None


class BranchSelection(BaseModel):
    message_id: UUID


class ConversationSearchItem(BaseModel):
    conversation_id: UUID
    title: str
    matched_message_id: UUID | None
    matched_role: str | None
    snippet: str
    updated_at: datetime
