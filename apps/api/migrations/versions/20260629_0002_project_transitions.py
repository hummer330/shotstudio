"""project transitions

Revision ID: 20260629_0002
Revises: 20260628_0001
Create Date: 2026-06-29 09:30:00.000000
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "20260629_0002"
down_revision: str | None = "20260628_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

project_status = postgresql.ENUM(name="project_status", create_type=False)


def upgrade() -> None:
    op.create_table(
        "project_transitions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("from_status", project_status, nullable=False),
        sa.Column("to_status", project_status, nullable=False),
        sa.Column("trigger", sa.String(length=120), nullable=False),
        sa.Column("actor", sa.String(length=120), nullable=False),
        sa.Column("metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_project_transitions_project_created",
        "project_transitions",
        ["project_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_project_transitions_project_created", table_name="project_transitions")
    op.drop_table("project_transitions")
