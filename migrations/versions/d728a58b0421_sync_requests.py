"""Durable idempotency for manual synchronization."""

import sqlalchemy as sa
from alembic import op

revision = "d728a58b0421"
down_revision = "b82e5903fc14"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "sync_requests",
        sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id"), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), primary_key=True),
        sa.Column("key", sa.Uuid(), primary_key=True),
        sa.Column("request_hash", sa.String(), nullable=False),
        sa.Column("job_id", sa.Uuid(), sa.ForeignKey("sync_jobs.id"), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("sync_requests")
