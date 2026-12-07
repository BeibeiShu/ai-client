from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated

from pydantic import BeforeValidator, PlainSerializer


class ProviderErrorCode(StrEnum):
    AUTH = "auth"
    RATE_LIMIT = "rate_limit"
    INVALID_REQUEST = "invalid_request"
    CONTEXT_LENGTH = "context_length"
    CONTENT_FILTER = "content_filter"
    TIMEOUT = "timeout"
    SERVER = "server"
    NETWORK = "network"
    UNKNOWN = "unknown"


def _safe_raw(raw: object) -> dict[str, int] | None:
    # Vendor messages and arbitrary metadata can contain credentials.
    if isinstance(raw, dict):
        status = raw.get("status_code")
        if type(status) is int and 100 <= status <= 599:
            return {"status_code": status}
    return None


@dataclass(frozen=True, repr=False)
class ProviderError(Exception):
    """Use an application-written message and pass vendor details via raw."""

    code: ProviderErrorCode
    message: str
    retryable: bool = False
    retry_after_seconds: float | None = None
    raw: Annotated[
        dict[str, int] | None, BeforeValidator(_safe_raw), PlainSerializer(_safe_raw)
    ] = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "raw", _safe_raw(self.raw))
        Exception.__init__(self, self.message)
