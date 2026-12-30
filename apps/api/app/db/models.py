from datetime import datetime
from decimal import Decimal
from secrets import randbits
from time import time_ns
from uuid import UUID

import sqlalchemy as sa
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, synonym


def uuid7() -> UUID:
    """Generate a UUIDv7 with a millisecond timestamp and random bits."""
    timestamp = time_ns() // 1_000_000
    value = (timestamp << 80) | (0x7 << 76) | (randbits(12) << 64)
    value |= (0b10 << 62) | randbits(62)
    return UUID(int=value)


class Base(DeclarativeBase):
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now(), onupdate=sa.func.now()
    )


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        sa.CheckConstraint("theme IN ('light', 'dark', 'system')", name="ck_users_theme"),
        sa.CheckConstraint("role IN ('admin', 'user')", name="ck_users_role"),
    )

    username: Mapped[str | None] = mapped_column(sa.String(), unique=True)
    email: Mapped[str] = mapped_column(sa.String(), unique=True)
    display_name: Mapped[str] = mapped_column(sa.String())
    default_system_prompt: Mapped[str | None] = mapped_column(sa.Text())
    theme: Mapped[str] = mapped_column(sa.String(16), server_default="system")
    password_hash: Mapped[str | None] = mapped_column(sa.String())
    is_active: Mapped[bool] = mapped_column(sa.Boolean(), server_default=sa.true())
    session_version: Mapped[int] = mapped_column(sa.Integer(), server_default="0")
    role: Mapped[str] = mapped_column(sa.String(16), server_default="user")


class Provider(Base):
    __tablename__ = "providers"

    user_id: Mapped[UUID] = mapped_column(sa.ForeignKey("users.id"))
    name: Mapped[str] = mapped_column(sa.String())
    type: Mapped[str] = mapped_column(sa.String())
    base_url: Mapped[str] = mapped_column(sa.String())
    credential_ref: Mapped[str] = mapped_column(sa.String())
    is_enabled: Mapped[bool] = mapped_column(sa.Boolean(), server_default=sa.true())
    extra_config: Mapped[dict] = mapped_column(JSONB, server_default=sa.text("'{}'::jsonb"))


class AIModel(Base):
    __tablename__ = "models"

    provider_id: Mapped[UUID] = mapped_column(sa.ForeignKey("providers.id"))
    display_name: Mapped[str] = mapped_column(sa.String())
    deployment_name: Mapped[str] = mapped_column(sa.String())
    capabilities: Mapped[dict] = mapped_column(JSONB, server_default=sa.text("'{}'::jsonb"))
    is_enabled: Mapped[bool] = mapped_column(sa.Boolean(), server_default=sa.true())
    sort_order: Mapped[int] = mapped_column(sa.Integer(), server_default="0")


class Conversation(Base):
    __tablename__ = "conversations"
    __table_args__ = (
        sa.CheckConstraint(
            "title_source IN ('auto', 'manual')", name="ck_conversations_title_source"
        ),
        sa.Index("ix_conversations_user_updated", "user_id", "updated_at"),
        sa.Index(
            "ix_conversations_title_trgm", "title", postgresql_using="gin", postgresql_ops={"title": "gin_trgm_ops"}
        ),
    )

    user_id: Mapped[UUID] = mapped_column(sa.ForeignKey("users.id"))
    title: Mapped[str] = mapped_column(sa.String())
    title_source: Mapped[str] = mapped_column(sa.String(), server_default="auto")
    default_model_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("models.id"))
    system_prompt: Mapped[str | None] = mapped_column(sa.Text())
    reasoning_effort: Mapped[str | None] = mapped_column(sa.String())
    active_leaf_message_id: Mapped[UUID | None] = mapped_column(
        sa.ForeignKey(
            "messages.id", name="fk_conversations_active_leaf_message_id",
            use_alter=True, ondelete="SET NULL",
        )
    )
    current_leaf_message_id = synonym("active_leaf_message_id")
    is_pinned: Mapped[bool] = mapped_column(sa.Boolean(), server_default=sa.false())
    is_archived: Mapped[bool] = mapped_column(sa.Boolean(), server_default=sa.false())
    project_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("projects.id", ondelete="SET NULL"), index=True)
    deleted_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (
        sa.CheckConstraint(
            "role IN ('user', 'assistant', 'system', 'tool')", name="ck_messages_role"
        ),
        sa.CheckConstraint(
            "status IN ('streaming', 'complete', 'stopped', 'error')", name="ck_messages_status"
        ),
        sa.Index("ix_messages_conversation_created", "conversation_id", "created_at"),
        sa.Index("ix_messages_parent_id", "parent_id"),
    )

    conversation_id: Mapped[UUID] = mapped_column(sa.ForeignKey("conversations.id"))
    parent_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("messages.id"))
    role: Mapped[str] = mapped_column(sa.String())
    status: Mapped[str] = mapped_column(sa.String(), server_default="streaming")
    model_id: Mapped[str | None] = mapped_column(sa.String())
    model_name: Mapped[str | None] = mapped_column(sa.String())
    reasoning_effort: Mapped[str | None] = mapped_column(sa.String())
    finish_reason: Mapped[str | None] = mapped_column(sa.String())
    citations: Mapped[list[dict] | None] = mapped_column(JSONB(none_as_null=True))
    error_info: Mapped[dict | None] = mapped_column(JSONB)
    deleted_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))


class File(Base):
    __tablename__ = "files"

    user_id: Mapped[UUID] = mapped_column(sa.ForeignKey("users.id"))
    original_name: Mapped[str] = mapped_column(sa.String())
    mime_type: Mapped[str] = mapped_column(sa.String())
    size_bytes: Mapped[int] = mapped_column(sa.BigInteger())
    sha256: Mapped[str] = mapped_column(sa.String())
    expires_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), index=True)
    storage_backend: Mapped[str] = mapped_column(sa.String(), server_default="local")
    storage_key: Mapped[str] = mapped_column(sa.String())
    rag_status: Mapped[str] = mapped_column(sa.String(), server_default="skipped")
    rag_chunk_count: Mapped[int] = mapped_column(sa.Integer(), server_default="0")
    extracted_text_status: Mapped[str] = mapped_column(sa.String(), server_default="pending")
    archive_ignored_count: Mapped[int | None] = mapped_column(sa.Integer())
    project_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    deleted_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))


class ArchiveEntry(Base):
    __tablename__ = "archive_entries"
    __table_args__ = (
        sa.UniqueConstraint("file_id", "path", name="uq_archive_entries_file_path"),
        sa.Index("ix_archive_entries_search_vector", "search_vector", postgresql_using="gin"),
    )

    file_id: Mapped[UUID] = mapped_column(sa.ForeignKey("files.id", ondelete="CASCADE"))
    path: Mapped[str] = mapped_column(sa.String(512))
    size_bytes: Mapped[int] = mapped_column(sa.Integer())
    text_content: Mapped[str] = mapped_column(sa.Text())
    search_vector: Mapped[str | None] = mapped_column(
        TSVECTOR(), sa.Computed("to_tsvector('simple', left(text_content, 65536))", persisted=True),
    )
    selected: Mapped[bool] = mapped_column(sa.Boolean(), server_default=sa.true())


class DocumentChunk(Base):
    __tablename__ = "document_chunks"
    __table_args__ = (
        sa.Index("ix_document_chunks_user_attachment", "user_id", "attachment_id"),
        sa.Index(
            "ix_document_chunks_embedding", "embedding", postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    attachment_id: Mapped[UUID] = mapped_column(sa.ForeignKey("files.id", ondelete="CASCADE"))
    user_id: Mapped[UUID] = mapped_column(sa.ForeignKey("users.id", ondelete="CASCADE"))
    chunk_index: Mapped[int] = mapped_column(sa.Integer())
    page_number: Mapped[int | None] = mapped_column(sa.Integer())
    content: Mapped[str] = mapped_column(sa.Text())
    embedding: Mapped[list[float]] = mapped_column(Vector(1536))


class MessagePart(Base):
    __tablename__ = "message_parts"
    __table_args__ = (
        sa.CheckConstraint(
            "type IN ('text', 'image', 'file', 'tool_call', 'tool_result', 'reasoning_summary')", name="ck_message_parts_type"
        ),
        sa.Index(
            "ix_message_parts_text_content_trgm", "text_content", postgresql_using="gin", postgresql_ops={"text_content": "gin_trgm_ops"}
        ),
    )

    message_id: Mapped[UUID] = mapped_column(sa.ForeignKey("messages.id"))
    position: Mapped[int] = mapped_column(sa.Integer())
    type: Mapped[str] = mapped_column(sa.String())
    text_content: Mapped[str | None] = mapped_column(sa.Text())
    file_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("files.id"))
    data: Mapped[dict] = mapped_column(JSONB, server_default=sa.text("'{}'::jsonb"))


class FileContent(Base):
    __tablename__ = "file_contents"

    file_id: Mapped[UUID] = mapped_column(sa.ForeignKey("files.id"), unique=True)
    text_content: Mapped[str] = mapped_column(sa.Text())
    extractor: Mapped[str] = mapped_column(sa.String())
    char_count: Mapped[int] = mapped_column(sa.Integer())


class UsageLog(Base):
    __tablename__ = "usage_logs"

    user_id: Mapped[UUID] = mapped_column(sa.ForeignKey("users.id"))
    message_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("messages.id"), index=True)
    model_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("models.id"))
    input_tokens: Mapped[int] = mapped_column(sa.Integer(), server_default="0")
    output_tokens: Mapped[int] = mapped_column(sa.Integer(), server_default="0")
    reasoning_tokens: Mapped[int] = mapped_column(sa.Integer(), server_default="0")
    cached_tokens: Mapped[int] = mapped_column(sa.Integer(), server_default="0")
    latency_ms: Mapped[int | None] = mapped_column(sa.Integer())
    cost_estimate: Mapped[Decimal | None] = mapped_column(sa.Numeric(18, 8))
    input_cost_estimate: Mapped[Decimal | None] = mapped_column(sa.Numeric(18, 8))


class UserSettings(Base):
    __tablename__ = "user_settings"

    user_id: Mapped[UUID] = mapped_column(sa.ForeignKey("users.id"), unique=True)
    default_model_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("models.id"))
    theme: Mapped[str] = mapped_column(sa.String(), server_default="system")
    language: Mapped[str] = mapped_column(sa.String(), server_default="zh-CN")
    preferences: Mapped[dict] = mapped_column(JSONB, server_default=sa.text("'{}'::jsonb"))


class Project(Base):
    __tablename__ = "projects"

    user_id: Mapped[UUID] = mapped_column(sa.ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(sa.String(120))
    description: Mapped[str | None] = mapped_column(sa.Text())
    custom_instructions: Mapped[str | None] = mapped_column(sa.Text())
