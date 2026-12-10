"""Add projects table and project_id columns to conversations and files."""

import sqlalchemy as sa

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "projects",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("custom_instructions", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_projects_user_id"), "projects", ["user_id"])

    op.add_column("conversations", sa.Column("project_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_conversations_project_id", "conversations", "projects", ["project_id"], ["id"], ondelete="SET NULL",
    )
    op.create_index(op.f("ix_conversations_project_id"), "conversations", ["project_id"])

    op.add_column("files", sa.Column("project_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_files_project_id", "files", "projects", ["project_id"], ["id"], ondelete="CASCADE",
    )
    op.create_index(op.f("ix_files_project_id"), "files", ["project_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_files_project_id"), table_name="files")
    op.drop_constraint("fk_files_project_id", "files", type_="foreignkey")
    op.drop_column("files", "project_id")

    op.drop_index(op.f("ix_conversations_project_id"), table_name="conversations")
    op.drop_constraint("fk_conversations_project_id", "conversations", type_="foreignkey")
    op.drop_column("conversations", "project_id")

    op.drop_index(op.f("ix_projects_user_id"), table_name="projects")
    op.drop_table("projects")
