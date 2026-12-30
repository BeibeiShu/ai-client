"""Persist ZIP entry text and selection."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import TSVECTOR

from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("files", sa.Column("archive_ignored_count", sa.Integer()))
    op.create_table(
        "archive_entries",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("file_id", sa.Uuid(), sa.ForeignKey("files.id", ondelete="CASCADE"), nullable=False),
        sa.Column("path", sa.String(512), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("text_content", sa.Text(), nullable=False),
        sa.Column(
            "search_vector", TSVECTOR(), sa.Computed("to_tsvector('simple', left(text_content, 65536))", persisted=True),
        ),
        sa.Column("selected", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.UniqueConstraint("file_id", "path", name="uq_archive_entries_file_path"),
    )
    op.create_index("ix_archive_entries_search_vector", "archive_entries", ["search_vector"], postgresql_using="gin")


def downgrade() -> None:
    op.drop_table("archive_entries")
    op.drop_column("files", "archive_ignored_count")
