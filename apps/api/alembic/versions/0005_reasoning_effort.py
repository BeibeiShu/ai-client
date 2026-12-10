"""Store the selected reasoning effort on conversations and messages."""

import sqlalchemy as sa

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("conversations", sa.Column("reasoning_effort", sa.String()))
    op.add_column("messages", sa.Column("reasoning_effort", sa.String()))


def downgrade() -> None:
    op.drop_column("messages", "reasoning_effort")
    op.drop_column("conversations", "reasoning_effort")
