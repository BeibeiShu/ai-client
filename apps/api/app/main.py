from fastapi import FastAPI

from app.providers.registry import ProviderRegistry, register_builtin_adapters

app = FastAPI(title="AI Client", docs_url=None, redoc_url=None, openapi_url=None)

provider_registry = ProviderRegistry()
register_builtin_adapters(provider_registry)
app.state.provider_registry = provider_registry
