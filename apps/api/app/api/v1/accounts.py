from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, model_validator
from sqlalchemy import func, select
from starlette.concurrency import run_in_threadpool

from app.api.deps import AdminUser, CurrentUser, DBSession
from app.api.errors import APIError
from app.api.v1.auth import AccountDetails, NewPassword, Role, UserInfo, commit_account
from app.core.config import Settings
from app.db.models import AIModel, Provider, UsageLog, User
from app.providers.azure_pricing import azure_token_price
from app.services.auth import hash_password

router = APIRouter()


class UsageTotals(BaseModel):
    total_tokens: int = 0
    unpriced_tokens: int = 0
    estimated_nok: Decimal = Decimal(0)

    def add(self, other: "UsageTotals") -> None:
        self.total_tokens += other.total_tokens
        self.unpriced_tokens += other.unpriced_tokens
        self.estimated_nok += other.estimated_nok


class UsageSummary(UsageTotals):
    usd_nok_rate: Decimal


class AccountCreate(AccountDetails):
    password: NewPassword


class AccountManagementUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    is_active: bool | None = None
    password: NewPassword | None = None

    @model_validator(mode="after")
    def require_change(self):
        if self.is_active is None and self.password is None:
            raise ValueError("Provide an account status or a new password.")
        return self


class AccountUsage(UsageTotals):
    id: UUID
    username: str | None
    email: str
    display_name: str
    role: Role
    is_active: bool
    is_deleted: bool


class AdminUsage(UsageSummary):
    users: list[AccountUsage]


async def usage_by_user(
    session: DBSession, settings: Settings, user_id: UUID | None = None,
) -> dict[UUID, UsageTotals]:
    long_context = UsageLog.input_tokens > settings.azure_long_context_threshold
    query = (
        select(
            UsageLog.user_id, AIModel.deployment_name, Provider.type, long_context,
            func.sum(UsageLog.input_tokens), func.sum(UsageLog.output_tokens),
            func.sum(func.least(UsageLog.cached_tokens, UsageLog.input_tokens)),
        )
        .outerjoin(AIModel, AIModel.id == UsageLog.model_id)
        .outerjoin(Provider, Provider.id == AIModel.provider_id)
        .group_by(UsageLog.user_id, AIModel.deployment_name, Provider.type, long_context)
    )
    if user_id is not None:
        query = query.where(UsageLog.user_id == user_id)
    totals: dict[UUID, UsageTotals] = {}
    for owner, deployment, provider_type, is_long, input_tokens, output_tokens, cached in await session.execute(query):
        rate = azure_token_price(settings, deployment, is_long) if provider_type == "azure_foundry" else None
        tokens = input_tokens + output_tokens
        total = totals.setdefault(owner, UsageTotals())
        total.total_tokens += tokens
        if rate is None:
            total.unpriced_tokens += tokens
        else:
            cached_rate = rate.cached_input if rate.cached_input is not None else rate.input
            usd = ((input_tokens - cached) * rate.input + cached * cached_rate + output_tokens * rate.output)
            total.estimated_nok += usd * settings.usd_to_nok / 1_000_000
    return totals


@router.get("/auth/me/usage")
async def account_usage(request: Request, session: DBSession, user: CurrentUser) -> UsageSummary:
    settings = request.app.state.settings
    totals = (await usage_by_user(session, settings, user.id)).get(user.id, UsageTotals())
    return UsageSummary(**totals.model_dump(), usd_nok_rate=settings.usd_to_nok)


@router.get("/admin/users")
async def list_accounts(request: Request, session: DBSession, admin: AdminUser) -> AdminUsage:
    settings = request.app.state.settings
    totals = await usage_by_user(session, settings)
    site = UsageTotals()
    accounts = []
    for user in await session.scalars(select(User).order_by(User.is_active.desc(), User.email)):
        total = totals.get(user.id, UsageTotals())
        site.add(total)
        accounts.append(AccountUsage(
            **total.model_dump(), id=user.id, username=user.username, email=user.email,
            display_name=user.display_name, role=user.role, is_active=user.is_active,
            is_deleted=not user.is_active and user.password_hash is None,
        ))
    return AdminUsage(**site.model_dump(), usd_nok_rate=settings.usd_to_nok, users=accounts)


@router.post("/admin/users", status_code=201)
async def create_account(body: AccountCreate, session: DBSession, admin: AdminUser) -> UserInfo:
    user = User(
        **body.model_dump(exclude={"password"}),
        password_hash=await run_in_threadpool(hash_password, body.password),
    )
    session.add(user)
    await commit_account(session)
    return UserInfo.model_validate(user)


async def managed_account(user_id: UUID, session: DBSession, admin: AdminUser) -> User:
    user = await session.get(User, user_id, with_for_update=True, populate_existing=True)
    if user is None:
        raise APIError(404, "not_found", "Account not found.")
    if user.id == admin.id or user.role == "admin":
        raise APIError(409, "protected_account", "Manage administrator credentials in personal account settings.")
    return user


@router.patch("/admin/users/{user_id}", status_code=204)
async def update_managed_account(
    user_id: UUID, body: AccountManagementUpdate, session: DBSession, admin: AdminUser,
) -> None:
    user = await managed_account(user_id, session, admin)
    if not user.is_active and user.password_hash is None:
        raise APIError(409, "deleted_account", "This account was deleted.")
    if body.password is not None:
        user.password_hash = await run_in_threadpool(hash_password, body.password)
    if body.is_active is not None and body.is_active != user.is_active:
        user.is_active = body.is_active
        user.session_version += 1
    await session.commit()


@router.delete("/admin/users/{user_id}", status_code=204)
async def delete_account(user_id: UUID, session: DBSession, admin: AdminUser) -> None:
    user = await managed_account(user_id, session, admin)
    user.is_active = False
    user.password_hash = None
    await session.commit()
