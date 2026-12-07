from .base import CredentialResolver, ProviderAdapter, ProviderConfig


class ProviderRegistry:
    def __init__(self) -> None:
        self._adapters: dict[str, type[ProviderAdapter]] = {}

    def register(self, type_name: str, adapter_class: type[ProviderAdapter]) -> None:
        self._adapters[type_name] = adapter_class

    def create(
        self, config: ProviderConfig, credential_resolver: CredentialResolver
    ) -> ProviderAdapter:
        adapter_class = self._adapters.get(config.type)
        if adapter_class is None:
            raise ValueError(f"Unknown provider type: {config.type!r}")
        return adapter_class(config, credential_resolver)


def register_builtin_adapters(registry: ProviderRegistry) -> None:
    from .azure_foundry import AzureFoundryAdapter

    registry.register(AzureFoundryAdapter.type_name, AzureFoundryAdapter)
