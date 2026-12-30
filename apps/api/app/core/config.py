from decimal import Decimal
from pathlib import Path
from secrets import token_urlsafe
from typing import Literal

from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class TokenPrice(BaseModel):
    input: Decimal = Field(ge=0)
    output: Decimal = Field(ge=0)
    cached_input: Decimal | None = Field(default=None, ge=0)
    cache_write_30min: Decimal | None = Field(default=None, ge=0)
    cache_write_12hr: Decimal | None = Field(default=None, ge=0)


class ContextTokenPrices(BaseModel):
    short: TokenPrice
    long: TokenPrice


class Settings(BaseSettings):
    database_url: str
    enable_api_docs: bool = True
    cors_origins: list[str] = ["*"]
    default_user_email: str = "dev@example.test"
    admin_username: str = "beibei"
    admin_password: str = Field(default="123456", repr=False)
    auth_secret_key: str = Field(default_factory=lambda: token_urlsafe(32), repr=False)
    cookie_secure: bool = False
    auth_cookie_name: str = "ai_client_session"
    storage_dir: Path = Path("./data/uploads")
    generated_file_retention_days: int = Field(default=30, ge=1)
    generated_file_max_bytes: int = Field(default=20 * 1024**2, ge=1024, le=20 * 1024**2)
    zip_max_upload_bytes: int = Field(default=50 * 1024**2, gt=0, le=50 * 1024**2)
    zip_max_uncompressed_bytes: int = Field(default=200 * 1024**2, gt=0, le=200 * 1024**2)
    zip_max_entries: int = Field(default=2000, gt=0, le=2000)
    zip_max_member_bytes: int = Field(default=2 * 1024**2, gt=0, le=2 * 1024**2)
    azure_foundry_base_url: str | None = None
    azure_foundry_embedding_deployment: str | None = None
    azure_token_billing_scope: Literal["global", "data_zone"] = "global"
    azure_long_context_threshold: int = Field(default=272_000, gt=0)
    azure_token_prices_usd_per_million: dict[str, ContextTokenPrices] = Field(default_factory=dict)
    usd_to_nok: Decimal = Field(default=Decimal("9.84"), gt=0)
    azure_image_endpoint: str | None = None
    azure_image_api_key: str | None = Field(default=None, repr=False)
    azure_image_deployment: str | None = None
    rag_chunk_threshold_chars: int = 10000
    link_fetch_limit: int = Field(default=3, ge=1, le=3)
    link_max_response_bytes: int = Field(default=512 * 1024, gt=0, le=512 * 1024)
    link_max_text_chars: int = Field(default=6000, gt=0, le=6000)
    link_max_redirects: int = Field(default=3, ge=0, le=3)
    link_timeout_seconds: float = Field(default=6, gt=0, le=20)
    link_browser_enabled: bool = False
    openalex_mailto: str = ""

    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[2] / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )
