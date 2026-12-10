import os
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from typing import Any, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from pydantic_settings import DotEnvSettingsSource

from app.core.config import Settings

from .errors import ProviderError, ProviderErrorCode
from .types import ChatRequest, ChatResponse, ModelCapabilities, ModelInfo, StreamEvent


class ProviderConfig(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    id: UUID | str
    type: str
    name: str
    base_url: str | None = Field(default=None, repr=False)
    credential_ref: str | None = Field(default=None, repr=False)
    extra_config: dict[str, Any] = Field(default_factory=dict, repr=False)


class CredentialResolver(Protocol):
    def resolve(self, credential_ref: str) -> str: ...


class EnvCredentialResolver:
    def resolve(self, credential_ref: str) -> str:
        credential = os.environ.get(credential_ref)
        if credential is None:
            dotenv = DotEnvSettingsSource(Settings, case_sensitive=True)
            credential = dotenv.env_vars.get(credential_ref)
        if not credential:
            raise ProviderError(ProviderErrorCode.AUTH, "Provider credential is missing")
        return credential


class ProviderAdapter(ABC):
    def __init__(self, config: ProviderConfig, credential_resolver: CredentialResolver):
        self.config = config
        self.credential_resolver = credential_resolver

    @abstractmethod
    async def list_models(self) -> list[ModelInfo]:
        raise NotImplementedError

    @abstractmethod
    def stream_chat(self, request: ChatRequest) -> AsyncIterator[StreamEvent]:
        """Implement this as an async generator consumed directly with async for."""
        raise NotImplementedError

    @abstractmethod
    async def chat(self, request: ChatRequest) -> ChatResponse:
        raise NotImplementedError

    @abstractmethod
    def get_capabilities(self, model_id: str) -> ModelCapabilities:
        raise NotImplementedError
