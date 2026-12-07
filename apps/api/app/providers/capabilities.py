from typing import Any

from .types import ModelCapabilities

# Editable entries for local deployment prefixes. Add verified capabilities here.
_BUILTIN_CAPABILITIES = {
    "text-only-": ModelCapabilities(),
}


def get_builtin_capabilities(model_id: str) -> ModelCapabilities:
    for prefix in sorted(_BUILTIN_CAPABILITIES, key=len, reverse=True):
        if model_id.startswith(prefix):
            return _BUILTIN_CAPABILITIES[prefix].model_copy()
    return ModelCapabilities()


def merge_capabilities(
    builtin: ModelCapabilities, overrides: dict[str, Any]
) -> ModelCapabilities:
    return ModelCapabilities.model_validate(builtin.model_dump() | overrides)
