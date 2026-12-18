"""Create the default development user and Azure Foundry deployments."""

import asyncio

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.db.models import AIModel, Provider, User
from app.db.session import session_factory
from app.providers.capabilities import get_builtin_capabilities


async def seed(session: AsyncSession, *, email: str, base_url: str) -> None:
    async with session.begin():
        await session.execute(
            insert(User)
            .values(email=email, display_name="Default User")
            .on_conflict_do_nothing(index_elements=[User.email])
        )
        user = (await session.scalars(
            select(User).where(User.email == email).with_for_update()
        )).one()
        provider = await session.scalar(
            select(Provider)
            .where(Provider.user_id == user.id, Provider.type == "azure_foundry")
            .order_by(Provider.id)
        )
        if provider is None:
            provider = Provider(user_id=user.id, type="azure_foundry", name="Azure AI Foundry")
            session.add(provider)
        provider.base_url = base_url
        provider.credential_ref = "AZURE_FOUNDRY_API_KEY"
        config = provider.extra_config or {}
        deployments = list(config.get("deployments", []))
        deployment_names = {
            item if isinstance(item, str) else item.get("name") for item in deployments
        }
        await session.flush()
        for sort_order, (deployment_name, display_name) in enumerate((
            ("gpt-6.3-astra", "GPT-6.3 Astra"),
            ("gpt-6.2-astra", "GPT-6.2 Astra"),
            ("gpt-6.2-sol", "GPT-6.2 Sol"),
            ("gpt-6.1-terra", "GPT-6.1 Terra"),
            ("gpt-6-luna", "GPT-6 Luna"),
        )):
            if deployment_name not in deployment_names:
                deployments.append({"name": deployment_name, "display_name": display_name})
            model = await session.scalar(
                select(AIModel)
                .where(
                    AIModel.provider_id == provider.id, AIModel.deployment_name == deployment_name
                )
                .order_by(AIModel.id)
            )
            if model is None:
                model = AIModel(
                    provider_id=provider.id,
                    display_name=display_name,
                    deployment_name=deployment_name,
                    capabilities={},
                )
                session.add(model)
            model.display_name = display_name
            model.sort_order = sort_order
            if deployment_name in ("gpt-6.1-terra", "gpt-6-luna"):
                model.is_enabled = True
            model.capabilities = {
                **model.capabilities,
                "vision": get_builtin_capabilities(deployment_name).vision,
            }
        provider.extra_config = {**config, "deployments": deployments}


async def main() -> None:
    settings = Settings()
    if not settings.azure_foundry_base_url:
        raise SystemExit("Set AZURE_FOUNDRY_BASE_URL before running the development seed.")
    async with session_factory()() as session:
        await seed(
            session, email=settings.default_user_email, base_url=settings.azure_foundry_base_url
        )
    print("Development seed complete.")


if __name__ == "__main__":
    asyncio.run(main())
