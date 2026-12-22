from datetime import timedelta
from importlib import import_module
from uuid import uuid4

from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import select

from kivora.db import now
from kivora.models import Outbox, Repository, SyncJob


async def test_pending_only_backfill_and_safe_repeat(repository, sessions):
    def migrate(conn, action, target):
        config = Config("alembic.ini")
        config.attributes["connection"] = conn
        action(config, target)

    def repeat(conn):
        module = import_module("migrations.versions.b82e5903fc14_outbox")
        with Operations.context(MigrationContext.configure(conn)):
            module.backfill()

    async with sessions.begin() as db:
        conn = await db.connection()
        await conn.run_sync(migrate, command.downgrade, "adb416c9c41d")
        initial = await db.scalar(select(Repository))
        jobs = [await db.scalar(select(SyncJob))]
        for i, status in enumerate(
            ("running", "running", "retrying", "failed", "succeeded"), start=1
        ):
            repo = Repository(
                workspace_id=initial.workspace_id,
                project_id=initial.project_id,
                installation_id=initial.installation_id,
                external_id=200 + i,
                full_name=f"test/{i}",
                url=initial.url,
            )
            db.add(repo)
            await db.flush()
            running = status == "running"
            job = SyncJob(
                repository_id=repo.id,
                status=status,
                trigger="webhook",
                attempts=2,
                lease_id=uuid4() if running else None,
                rerun=running,
                lease_until=now() + timedelta(minutes=1 if i == 1 else -1) if running else None,
                available_at=now() + timedelta(seconds=75) if status == "retrying" else now(),
                finished_at=now() if status in ("failed", "succeeded") else None,
            )
            db.add(job)
            jobs.append(job)
        await db.flush()
        await conn.run_sync(migrate, command.upgrade, "head")
        ids = set(await db.scalars(select(Outbox.id)))
        await conn.run_sync(repeat)
        rows = (await db.scalars(select(Outbox))).all()
        assert len(rows) == 4 and {r.id for r in rows} == ids
        assert {r.aggregate_id: r.available_at for r in rows} == {
            j.id: j.lease_until or j.available_at for j in jobs[:4]
        }
        assert len(list(await db.scalars(select(SyncJob)))) == 6
        assert (await db.get(SyncJob, jobs[1].id)).rerun
