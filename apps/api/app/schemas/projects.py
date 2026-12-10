from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, field_validator


class ProjectCreate(BaseModel):
    name: str
    description: str | None = None
    custom_instructions: str | None = None

    @field_validator("name")
    @classmethod
    def name_not_empty(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Project name must not be empty.")
        return stripped

    @field_validator("description", "custom_instructions")
    @classmethod
    def normalize_optional_text(cls, value: str | None) -> str | None:
        if value is not None and isinstance(value, str):
            stripped = value.strip()
            return stripped if stripped else None
        return value


class ProjectUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    custom_instructions: str | None = None

    @field_validator("name")
    @classmethod
    def name_not_empty(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("Project name must not be empty.")
        return value


class ProjectRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    user_id: UUID
    name: str
    description: str | None
    custom_instructions: str | None
    created_at: datetime
    updated_at: datetime


class ProjectListItem(ProjectRead):
    conversation_count: int
    file_count: int


class ProjectPage(BaseModel):
    items: list[ProjectListItem]
