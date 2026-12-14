import asyncio
from contextlib import asynccontextmanager, suppress

from fastapi import APIRouter, Depends, FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from starlette.exceptions import HTTPException

from app import __version__
from app.api.deps import get_current_user
from app.api.errors import http_error, internal_error, validation_error
from app.api.v1 import (
    accounts,
    auth,
    chat,
    conversations,
    files,
    health,
    images,
    messages,
    models,
    projects,
    sync,
)
from app.core.config import Settings
from app.db.session import session_factory
from app.providers.registry import ProviderRegistry, register_builtin_adapters
from app.services.auth import seed_admin
from app.services.chat import recover_interrupted_messages
from app.services.documents import (
    cleanup_documents,
    document_tasks,
    recover_document_jobs,
)
from app.services.images import image_tasks
from app.services.storage import get_storage
from app.services.sync import SyncBroadcaster


@asynccontextmanager
async def lifespan(app: FastAPI):
    register_builtin_adapters(app.state.provider_registry)
    sessions = session_factory()
    await seed_admin(sessions, app.state.settings)
    await recover_interrupted_messages(sessions)
    await recover_document_jobs(sessions)
    cleanup = asyncio.create_task(cleanup_documents(sessions, get_storage()))
    try:
        yield
    finally:
        cleanup.cancel()
        with suppress(asyncio.CancelledError):
            await cleanup
        await asyncio.gather(*image_tasks, *document_tasks, return_exceptions=True)


def create_app() -> FastAPI:
    # App construction does not require database credentials.
    settings = Settings(database_url="")
    docs_enabled = settings.enable_api_docs
    app = FastAPI(
        title="AI Client",
        version=__version__,
        lifespan=lifespan,
        docs_url="/docs" if docs_enabled else None,
        redoc_url=None,
        openapi_url="/openapi.json" if docs_enabled else None,
    )

    provider_registry = ProviderRegistry()
    app.state.provider_registry = provider_registry

    app.state.settings = settings
    app.state.sync_broadcaster = SyncBroadcaster()

    app.include_router(health.router)
    app.include_router(health.router, prefix="/api/v1")
    app.include_router(auth.public_router, prefix="/api/v1")
    api_v1 = APIRouter(prefix="/api/v1", dependencies=[Depends(get_current_user)])
    for router in (auth, accounts, models, conversations, messages, chat, files, images, projects, sync):
        api_v1.include_router(router.router)
    app.include_router(api_v1)

    app.add_exception_handler(HTTPException, http_error)
    app.add_exception_handler(RequestValidationError, validation_error)
    app.add_exception_handler(Exception, internal_error)
    wildcard_cors = "*" in settings.cors_origins
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[] if wildcard_cors else settings.cors_origins,
        allow_origin_regex=r"^https?://.+" if wildcard_cors else None,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Content-Type", "X-Account-ID"],
    )
    return app


app = create_app()
