"""Add account roles and provision the initial UiT users."""

from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

# Independently salted PBKDF2-SHA256 hashes for the one-time bootstrap accounts.
INITIAL_ACCOUNTS = (
    ("user1@example.com",
     "280b23290cba329848e044e92ef3d80d:7df3c5b1fb883776cc95a538967973e320a94e6c6406e4af412dc98f2ad2cb3f"),
    ("user2@example.com",
     "c84d1023f273935aad00ade215d844ce:3123cd590b89e713f6dfb43125759a3899128d276fc6cfe185ac21c95a3d04e4"),
    ("user3@example.com",
     "07e2033a9ceddec92a177b39f17c1299:d295fb1d6266a45a4b97d7ce5a216f07cd05f0787c544e0d4e63c8ec3d20d86c"),
    ("user4@example.com",
     "c10bd929fbe4b6d157dbc1a604549260:24f194b07eb78f6e997f1410657fdabdaa2442753034a902dc8f6b5f6bc4597a"),
    ("user5@example.com",
     "0c0e8c72bff57b508ec6ac320a025b7c:81dbd42b1da82643a0d1d490bd2865a899ce10195c7c045e03f1dc01872d08cf"),
)


def upgrade() -> None:
    op.add_column("users", sa.Column("role", sa.String(16), server_default="user", nullable=False))
    op.create_check_constraint("ck_users_role", "users", "role IN ('admin', 'user')")
    users = sa.table(
        "users", sa.column("id", sa.Uuid()), sa.column("username", sa.String()),
        sa.column("email", sa.String()), sa.column("display_name", sa.String()),
        sa.column("password_hash", sa.String()), sa.column("role", sa.String()),
    )
    op.execute(users.update().where(users.c.username == "beibei").values(role="admin"))
    for email, password_hash in INITIAL_ACCOUNTS:
        op.execute(insert(users).values(
            id=uuid4(), username=email, email=email, display_name=email, password_hash=password_hash,
        ).on_conflict_do_nothing())
    op.create_index("ix_usage_logs_message_id", "usage_logs", ["message_id"])


def downgrade() -> None:
    op.drop_index("ix_usage_logs_message_id", table_name="usage_logs")
    op.drop_constraint("ck_users_role", "users", type_="check")
    op.drop_column("users", "role")
