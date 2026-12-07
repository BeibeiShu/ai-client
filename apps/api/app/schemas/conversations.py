from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, field_validator


class ConversationCreate(BaseModel):
    title: str | None = None
    default_model_id: UUID | None = None
    system_prompt: str | None = None


class ConversationUpdate(ConversationCreate):
    is_pinned: bool | None = None
    is_archived: bool | None = None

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
    current_leaf_message_id: UUID | None
    is_pinned: bool
    is_archived: bool
    created_at: datetime
    updated_at: datetime


class ConversationPage(BaseModel):
    items: list[ConversationRead]
    next_cursor: str | None = None
