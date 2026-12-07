from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class MessagePartRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    position: int
    type: str
    text_content: str | None
    file_id: UUID | None
    data: dict[str, Any]


class MessageRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    conversation_id: UUID
    parent_id: UUID | None
    role: str
    status: str
    model_id: UUID | None
    finish_reason: str | None
    created_at: datetime
    updated_at: datetime
    parts: list[MessagePartRead]
