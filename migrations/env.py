import asyncio

from alembic import context
from sqlalchemy import inspect
from sqlalchemy.engine import Connection

from kivora.config import Settings
from kivora.db import engine_for
from kivora.infrastructure.openbao import openbao
from kivora.models import Base


def migrate(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=Base.metadata)
    with context.begin_transaction():
        context.run_migrations()


def grant_runtime(connection: Connection) -> None:
    # Only grant access to known application tables present at the target revision.
    tables = set(inspect(connection).get_table_names(schema="public"))
    permissions = {
        "kivora_outbox": {
            "SELECT, UPDATE (attempts, available_at, last_error, published_at)": {"outbox"},
        },
        "kivora_api": {
            "INSERT, SELECT (event_type, aggregate_id)": {"outbox"},
            "SELECT": {"changes"},
            "SELECT, INSERT": {
                "users",
                "workspaces",
                "projects",
                "github_deliveries",
                "sync_requests",
            },
            "SELECT, INSERT, DELETE": {
                "sessions",
                "memberships",
                "github_connect_states",
                "user_credentials",
            },
            "SELECT, INSERT, UPDATE": {"github_installations", "repositories", "sync_jobs"},
            # SELECT FOR UPDATE locks a catalog before binding a repository.
            "SELECT, INSERT, DELETE, UPDATE (expires_at)": {"github_catalogs"},
        },
        "kivora_worker": {
            "SELECT, INSERT, UPDATE (available_at, published_at)": {"outbox"},
            "SELECT, UPDATE": {"repositories"},
            "SELECT, INSERT, UPDATE": {"sync_jobs"},
            "SELECT, INSERT, UPDATE, DELETE": {"changes"},
            "SELECT (expires_at), DELETE": {"github_catalogs", "github_connect_states", "sessions"},
        },
    }
    for role, grants in permissions.items():
        for rights, targets in grants.items():
            for table in targets & tables:
                connection.exec_driver_sql(f"GRANT {rights} ON public.{table} TO {role}")

    if "user_credentials" in tables:
        for table, fields in {
            "user_credentials": "id, user_id, kind",
            "github_catalogs": "session_digest, installation_id",
            "github_connect_states": "session_digest, digest",
        }.items():
            connection.exec_driver_sql(
                f"GRANT SELECT (workspace_id, {fields}, ciphertext, key_version), "
                f"UPDATE (ciphertext, key_version) ON public.{table} TO kivora_rewrap"
            )


async def run() -> None:
    settings = Settings()
    async with openbao(settings, "migrate") as provider:
        engine = engine_for(settings, provider, "migrate")
        try:
            async with engine.begin() as connection:
                await connection.run_sync(migrate)
                await connection.run_sync(grant_runtime)
        finally:
            await engine.dispose()


if context.is_offline_mode():
    context.configure(dialect_name="postgresql", target_metadata=Base.metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
elif connection := context.config.attributes.get("connection"):
    migrate(connection)
else:
    asyncio.run(run())
