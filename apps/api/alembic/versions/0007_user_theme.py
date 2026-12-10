"""Store the account theme preference."""

import sqlalchemy as sa

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("theme", sa.String(16), nullable=False, server_default="system"))
    op.create_check_constraint("ck_users_theme", "users", "theme IN ('light', 'dark', 'system')")


def downgrade() -> None:
    op.drop_constraint("ck_users_theme", "users", type_="check")
    op.drop_column("users", "theme")
