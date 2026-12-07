from uuid import UUID

from pydantic import BaseModel

from app.providers.types import ModelCapabilities


class ModelRead(BaseModel):
    id: UUID
    provider_name: str
    display_name: str
    deployment_name: str
    capabilities: ModelCapabilities
