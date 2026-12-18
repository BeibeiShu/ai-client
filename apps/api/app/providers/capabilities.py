from typing import Any

from .types import ModelCapabilities

# Editable entries for local deployment prefixes. Add verified capabilities here.
_BUILTIN_CAPABILITIES = {
    "text-only-": ModelCapabilities(),
    "gpt-6.2-": ModelCapabilities(
        vision=True, reasoning=True, reasoning_efforts=["low", "medium", "high"]
    ),
    "gpt-6.3-astra": ModelCapabilities(
        reasoning=True, reasoning_efforts=["low", "medium", "high"]
    ),
    "gpt-6.2-astra": ModelCapabilities(
        vision=True,
        tools=True,
        reasoning=True,
        reasoning_efforts=["low", "medium", "high"],
        streaming=True,
        structured_output=True,
        context_window=1050000,
        max_output_tokens=128000,
    ),
    "gpt-6.2-sol": ModelCapabilities(
        vision=True,
        tools=True,
        reasoning=True,
        reasoning_efforts=["low", "medium", "high"],
        streaming=True,
        structured_output=True,
        context_window=1050000,
        max_output_tokens=128000,
    ),
    "gpt-6.1-terra": ModelCapabilities(
        vision=True,
        tools=True,
        reasoning=True,
        reasoning_efforts=["low", "medium", "high"],
        streaming=True,
        structured_output=True,
    ),
    "gpt-6-luna": ModelCapabilities(
        vision=True,
        tools=True,
        reasoning=True,
        reasoning_efforts=["low", "medium", "high"],
        streaming=True,
        structured_output=True,
        context_window=1050000,
        max_output_tokens=128000,
    ),
}


def get_builtin_capabilities(model_id: str) -> ModelCapabilities:
    if model_id.startswith("gpt-6.2-luna"):
        model_id = "gpt-6-luna"
    for prefix in sorted(_BUILTIN_CAPABILITIES, key=len, reverse=True):
        if model_id.startswith(prefix):
            return _BUILTIN_CAPABILITIES[prefix].model_copy(deep=True)
    return ModelCapabilities()


def merge_capabilities(
    builtin: ModelCapabilities, overrides: dict[str, Any]
) -> ModelCapabilities:
    overrides = dict(overrides)
    if "supports_vision" in overrides:
        overrides.setdefault("vision", overrides.pop("supports_vision"))
    return ModelCapabilities.model_validate(builtin.model_dump() | overrides)
