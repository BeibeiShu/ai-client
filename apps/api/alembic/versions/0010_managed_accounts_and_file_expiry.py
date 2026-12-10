"""Add managed account session versions and generated file expiration."""

import sqlalchemy as sa

from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("session_version", sa.Integer(), server_default="0", nullable=False))
    op.add_column("files", sa.Column("expires_at", sa.DateTime(timezone=True)))
    op.add_column("usage_logs", sa.Column("input_cost_estimate", sa.Numeric(18, 8)))
    op.create_index("ix_files_expires_at", "files", ["expires_at"])


def downgrade() -> None:
    op.drop_column("usage_logs", "input_cost_estimate")
    op.drop_index("ix_files_expires_at", table_name="files")
    op.drop_column("files", "expires_at")
    op.drop_column("users", "session_version")
