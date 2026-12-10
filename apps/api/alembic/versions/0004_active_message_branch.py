"""Backfill message ancestry and store the active branch."""

import sqlalchemy as sa

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

OLD_FK = "fk_conversations_current_leaf_message_id"
ACTIVE_FK = "fk_conversations_active_leaf_message_id"


def upgrade() -> None:
    op.drop_constraint(OLD_FK, "conversations", type_="foreignkey")
    op.alter_column(
        "conversations", "current_leaf_message_id", new_column_name="active_leaf_message_id"
    )
    op.create_foreign_key(
        ACTIVE_FK, "conversations", "messages", ["active_leaf_message_id"], ["id"],
        ondelete="SET NULL",
    )
    op.execute(sa.text("""
        WITH ordered AS (
            SELECT id, lag(id) OVER (
                PARTITION BY conversation_id ORDER BY created_at, id
            ) AS previous_id
            FROM messages
        )
        UPDATE messages SET parent_id = ordered.previous_id
        FROM ordered
        WHERE messages.id = ordered.id AND messages.parent_id IS NULL
            AND ordered.previous_id IS NOT NULL
    """))
    op.execute(sa.text("""
        UPDATE conversations SET active_leaf_message_id = (
            SELECT id FROM messages
            WHERE conversation_id = conversations.id AND deleted_at IS NULL
            ORDER BY created_at DESC, id DESC LIMIT 1
        )
    """))


def downgrade() -> None:
    op.drop_constraint(ACTIVE_FK, "conversations", type_="foreignkey")
    op.alter_column(
        "conversations", "active_leaf_message_id", new_column_name="current_leaf_message_id"
    )
    op.create_foreign_key(
        OLD_FK, "conversations", "messages", ["current_leaf_message_id"], ["id"]
    )
