"""Bind encrypted credentials and transient OAuth state to a workspace."""

import sqlalchemy as sa
from alembic import op

revision = "adb416c9c41d"
down_revision = "6e5624f71795"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Existing ten-minute flows have plaintext verifiers or no OAuth proof.
    # Invalidate them without affecting installed repositories or sessions.
    op.execute("DELETE FROM github_connect_states")
    op.execute("DELETE FROM github_catalogs")
    op.drop_column("github_connect_states", "verifier")
    for table in ("github_connect_states", "github_catalogs"):
        optional = table == "github_connect_states"
        op.add_column(table, sa.Column("ciphertext", sa.String(), nullable=optional))
        op.add_column(table, sa.Column("key_version", sa.Integer(), nullable=optional))
        condition = "key_version > 0"
        if optional:
            condition = "(ciphertext IS NULL) = (key_version IS NULL) AND " + condition
        op.create_check_constraint(f"ck_{table}_version", table, condition)
    op.create_table(
        "user_credentials",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("ciphertext", sa.String(), nullable=False),
        sa.Column("key_version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("kind IN ('gitlab','bitbucket','jira','slack','llm','agent')"),
        sa.CheckConstraint("key_version > 0"),
        sa.ForeignKeyConstraint(
            ["workspace_id", "user_id"],
            ["memberships.workspace_id", "memberships.user_id"],
            ondelete="CASCADE",
        ),
    )


def downgrade() -> None:
    # Refuse to silently destroy long-lived credentials or write plaintext on downgrade.
    op.execute("""
        DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM user_credentials) THEN
            RAISE EXCEPTION 'Migrate user credentials before downgrading';
        END IF;
        END $$;
    """)
    op.drop_table("user_credentials")
    for table in ("github_connect_states", "github_catalogs"):
        op.execute(f"DELETE FROM {table}")
        op.drop_constraint(f"ck_{table}_version", table, type_="check")
        op.drop_column(table, "key_version")
        op.drop_column(table, "ciphertext")
    op.add_column("github_connect_states", sa.Column("verifier", sa.String()))
