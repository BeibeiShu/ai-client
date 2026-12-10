"""Add a default system prompt and snapshot assistant model attribution."""

import sqlalchemy as sa

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("default_system_prompt", sa.Text(), nullable=True))
    op.drop_constraint("messages_model_id_fkey", "messages", type_="foreignkey")
    op.alter_column(
        "messages", "model_id", existing_type=sa.Uuid(), type_=sa.String(),
        postgresql_using="model_id::varchar",
    )
    op.add_column("messages", sa.Column("model_name", sa.String(), nullable=True))
    op.execute(
        "UPDATE messages SET model_name = models.display_name FROM models "
        "WHERE messages.role = 'assistant' AND messages.model_id = models.id::varchar"
    )


def downgrade() -> None:
    op.drop_column("messages", "model_name")
    op.execute(
        "UPDATE messages SET model_id = NULL WHERE model_id IS NOT NULL AND NOT EXISTS "
        "(SELECT 1 FROM models WHERE models.id::varchar = messages.model_id)"
    )
    op.alter_column(
        "messages", "model_id", existing_type=sa.String(), type_=sa.Uuid(),
        postgresql_using="model_id::uuid",
    )
    op.create_foreign_key("messages_model_id_fkey", "messages", "models", ["model_id"], ["id"])
    op.drop_column("users", "default_system_prompt")
