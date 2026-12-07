"""Create the default development user and Azure Foundry deployment."""

import asyncio

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.db.models import AIModel, Provider, User
from app.db.session import session_factory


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
        if not any(
            (item if isinstance(item, str) else item.get("name")) == "gpt-6.2-astra"
            for item in deployments
        ):
            deployments.append("gpt-6.2-astra")
        provider.extra_config = {**config, "deployments": deployments}
        await session.flush()
        model = await session.scalar(
            select(AIModel)
            .where(AIModel.provider_id == provider.id, AIModel.deployment_name == "gpt-6.2-astra")
            .order_by(AIModel.id)
        )
        if model is None:
            session.add(AIModel(
                provider_id=provider.id,
                display_name="GPT-6.2 Astra",
                deployment_name="gpt-6.2-astra",
            ))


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
