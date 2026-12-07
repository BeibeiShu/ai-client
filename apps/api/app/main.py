from fastapi import APIRouter, FastAPI
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException

from app.api.errors import http_error, internal_error, validation_error
from app.api.v1 import conversations, health, messages, models
from app.providers.registry import ProviderRegistry, register_builtin_adapters

app = FastAPI(title="AI Client", docs_url=None, redoc_url=None, openapi_url=None)

provider_registry = ProviderRegistry()
register_builtin_adapters(provider_registry)
app.state.provider_registry = provider_registry

api_v1 = APIRouter(prefix="/api/v1")
for router in (health.router, models.router, conversations.router, messages.router):
    api_v1.include_router(router)
app.include_router(api_v1)

app.add_exception_handler(HTTPException, http_error)
app.add_exception_handler(RequestValidationError, validation_error)
app.add_exception_handler(Exception, internal_error)
