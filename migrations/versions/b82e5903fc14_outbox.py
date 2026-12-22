"""Create one durable delivery record per pending synchronization."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "b82e5903fc14"
down_revision = "adb416c9c41d"
branch_labels = None
depends_on = None


def upgrade() -> None:
    ts = sa.DateTime(timezone=True)
    op.create_table(
        "outbox",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("event_type", sa.String(), nullable=False),
        sa.Column("schema_version", sa.Integer(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("aggregate_id", sa.Uuid(), nullable=False),
        sa.Column("payload", JSONB(), nullable=False),
        sa.Column("created_at", ts, nullable=False),
        sa.Column("available_at", ts, nullable=False),
        sa.Column("published_at", ts),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("last_error", sa.String()),
        sa.UniqueConstraint("event_type", "aggregate_id"),
    )
    op.create_index(
        "ix_outbox_due",
        "outbox",
        ["available_at", "id"],
        postgresql_where=sa.text("published_at IS NULL"),
    )
    backfill()


def backfill() -> None:
    # Stop legacy producers and workers first. Honor any outstanding lease.
    op.execute("""
        INSERT INTO outbox
            (id, event_type, schema_version, workspace_id, aggregate_id, payload,
             created_at, available_at, attempts)
        SELECT gen_random_uuid(), 'repository.sync.requested', 1, r.workspace_id, j.id,
               jsonb_build_object('repository_id',r.id,'project_id',r.project_id),
               j.created_at, CASE WHEN j.status='running' THEN coalesce(j.lease_until,now())
                                  ELSE j.available_at END, 0
        FROM sync_jobs j JOIN repositories r ON j.repository_id=r.id
        WHERE j.status IN ('queued','running','retrying')
        ON CONFLICT (event_type,aggregate_id) DO NOTHING
    """)


def downgrade() -> None:
    op.drop_table("outbox")
