from fastapi import APIRouter
from sqlalchemy import or_, select

from app.api.deps import CurrentUser, DBSession
from app.db.models import AIModel, Provider, User
from app.providers.capabilities import get_builtin_capabilities, merge_capabilities
from app.schemas.models import ModelRead

router = APIRouter()


def available_provider(user_id):
    shared_owners = select(User.id).where(User.role == "admin", User.is_active.is_(True))
    return or_(Provider.user_id == user_id, Provider.user_id.in_(shared_owners))


@router.get("/models")
async def list_models(session: DBSession, user: CurrentUser) -> list[ModelRead]:
    rows = await session.execute(
        select(AIModel, Provider.name)
        .join(Provider)
        .where(available_provider(user.id), Provider.is_enabled, AIModel.is_enabled)
        .order_by(AIModel.sort_order, AIModel.id)
    )
    return [
        ModelRead(
            id=model.id,
            provider_name=provider_name,
            display_name=model.display_name,
            deployment_name=model.deployment_name,
            capabilities=merge_capabilities(
                get_builtin_capabilities(model.deployment_name), model.capabilities
            ),
        )
        for model, provider_name in rows
    ]
