from hashlib import sha256
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from sqlalchemy import select, text

from kivora.access import Owner
from kivora.auth import protect_write
from kivora.db import DB
from kivora.limits import limit as enforce
from kivora.models import Repository, SyncJob, SyncRequest
from kivora.repositories import PREFIX, ActiveRepo
from kivora.sync.history import JobHistory, JobView
from kivora.sync.queue import enqueue

router = APIRouter(
    prefix=PREFIX + "/{repository_id}/syncs", tags=["sync"], dependencies=[Depends(protect_write)]
)


@router.post("", status_code=202, response_model=JobView)
async def manual(
    request: Request,
    db: DB,
    repo: ActiveRepo,
    owner: Owner,
    idempotency_key: Annotated[UUID | None, Header()] = None,
) -> SyncJob:
    await enforce(request, "manual", owner.user_id)
    if idempotency_key:
        scope = (repo.workspace_id, owner.user_id, idempotency_key)
        fingerprint = sha256(f"manual:{repo.project_id}:{repo.id}".encode()).hexdigest()
        # Serialize only requests with this scoped key, including conflicting payloads.
        await db.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:scope,0))"),
            {"scope": ":".join(map(str, scope))},
        )
        existing = await db.get(SyncRequest, scope)
        if existing:
            if existing.request_hash != fingerprint:
                raise HTTPException(409, "idempotency_conflict")
            return await db.get_one(SyncJob, existing.job_id)
    active = await db.scalar(
        select(Repository.active).where(Repository.id == repo.id).with_for_update()
    )
    if not active:
        raise HTTPException(404, "Active repository not found")
    job = await enqueue(db, repo.id, "manual")
    if idempotency_key:
        db.add(
            SyncRequest(
                workspace_id=repo.workspace_id,
                user_id=owner.user_id,
                key=idempotency_key,
                request_hash=fingerprint,
                job_id=job.id,
            )
        )
    await db.commit()
    return job


@router.get("", response_model=list[JobView])
async def history(
    request: Request,
    db: DB,
    repo: ActiveRepo,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[JobView]:
    cache: JobHistory = request.app.state.history
    return await cache.read(db, repo, limit, offset)


@router.get("/{job_id}", response_model=JobView)
async def status(db: DB, repo: ActiveRepo, job_id: UUID) -> SyncJob:
    job = await db.scalar(
        select(SyncJob).where(SyncJob.repository_id == repo.id, SyncJob.id == job_id)
    )
    if not job:
        raise HTTPException(404, "Sync not found")
    return job
