from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID, uuid4

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from kivora.db import Sessions, now
from kivora.events import Outcome, SyncRequested, record, reschedule
from kivora.github.client import GitHubError
from kivora.models import ACTIVE_JOB, Change, Outbox, Repository, SyncJob

MAX_ATTEMPTS = 4
LEASE = timedelta(minutes=3)


class LostLease(Exception):
    pass


@dataclass(frozen=True)
class Claim:
    job_id: UUID
    repository_id: UUID
    lease_id: UUID
    installation_id: int
    external_id: int


async def enqueue(db: AsyncSession, repository_id: UUID, trigger: str) -> SyncJob:
    # One row per active repository. Changes arriving during a run need one follow-up.
    statement = insert(SyncJob).values(repository_id=repository_id, trigger=trigger)
    statement = statement.on_conflict_do_update(
        index_elements=[SyncJob.repository_id],
        index_where=ACTIVE_JOB,
        set_={"rerun": SyncJob.status == "running"},
    )
    job = (
        await db.scalars(
            statement.returning(SyncJob), execution_options={"populate_existing": True}
        )
    ).one()
    await record(db, job)
    return job


async def claim(sessions: Sessions, event: SyncRequested) -> Claim | Outcome:
    async with sessions.begin() as db:
        row = await db.get(Outbox, event.event_id)
        if not row or SyncRequested.from_row(row) != event:
            return Outcome.DEAD
        job = await db.get(SyncJob, event.job_id, with_for_update=True)
        if not job or job.repository_id != event.repository_id:
            return Outcome.DEAD
        if job.status == "succeeded":
            return Outcome.DUPLICATE
        if job.status == "failed":
            return Outcome.DEAD
        timestamp = now()
        deadline = job.lease_until if job.status == "running" else job.available_at
        if deadline and deadline > timestamp:
            await reschedule(db, job)
            return Outcome.DEFERRED
        repo = await db.get(Repository, job.repository_id)
        if repo and (repo.project_id, repo.workspace_id) != (event.project_id, event.workspace_id):
            return Outcome.DEAD
        if not repo or not repo.active or job.attempts >= MAX_ATTEMPTS:
            job.status = "failed"
            job.error = "access_revoked" if not repo or not repo.active else "lease_expired"
            job.finished_at = timestamp
            job.lease_id = job.lease_until = None
            job.rerun = False
            return Outcome.DEAD
        if job.status == "running":
            job.error = "lease_expired"
        job.status = "running"
        job.attempts += 1
        job.started_at = job.started_at or timestamp
        job.lease_until = timestamp + LEASE
        job.lease_id = uuid4()
        job.rerun = False
        return Claim(job.id, repo.id, job.lease_id, repo.installation_id, repo.external_id)


async def locked_job(db: AsyncSession, task: Claim) -> SyncJob:
    job = await db.scalar(
        select(SyncJob)
        .where(
            SyncJob.id == task.job_id,
            SyncJob.status == "running",
            SyncJob.lease_id == task.lease_id,
        )
        .with_for_update()
    )
    if not job or not job.lease_until or job.lease_until <= now():
        raise LostLease
    job.lease_until = now() + LEASE
    return job


async def fail(sessions: Sessions, task: Claim, error: GitHubError) -> Outcome:
    async with sessions.begin() as db:
        if error.code == "access_revoked":
            repo = await db.get(Repository, task.repository_id, with_for_update=True)
            if repo and repo.installation_id == task.installation_id:
                repo.active = False
        job = await locked_job(db, task)
        job.error = error.code
        job.lease_id = job.lease_until = None
        if error.retry and job.attempts < MAX_ATTEMPTS:
            job.status = "retrying"
            delay = max(5 * 2 ** (job.attempts - 1), error.delay)
            if error.code == "rate_limited" and error.delay == 60:
                delay = max(delay, 60 * 2 ** (job.attempts - 1))
            job.available_at = now() + timedelta(seconds=delay)
            await reschedule(db, job)
            return Outcome.RETRY
        else:
            job.status = "failed"
            job.finished_at = now()
            job.rerun = False
            return Outcome.DEAD


async def succeed(
    sessions: Sessions, task: Claim, full_name: str, url: str, branch: str | None
) -> None:
    async with sessions.begin() as db:
        repo = await db.get(Repository, task.repository_id, with_for_update=True)
        job = await locked_job(db, task)
        if not repo or not repo.active or repo.installation_id != task.installation_id:
            raise GitHubError("access_revoked")
        # Only a complete traversal can retire objects missing from the source.
        await db.execute(
            delete(Change).where(Change.repository_id == repo.id, Change.seen_in != task.lease_id)
        )
        repo.full_name, repo.url, repo.default_branch = full_name, url, branch
        job.status = "succeeded"
        job.lease_id = job.lease_until = None
        job.error = None
        job.finished_at = repo.last_synced_at = now()
        if job.rerun:
            job.rerun = False
            await db.flush()
            await enqueue(db, repo.id, "follow_up")
