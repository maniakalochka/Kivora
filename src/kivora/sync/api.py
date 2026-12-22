from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel
from sqlalchemy import select

from kivora.access import Owner
from kivora.auth import protect_write
from kivora.db import DB
from kivora.limits import limit as enforce
from kivora.models import SyncJob
from kivora.repositories import PREFIX, ActiveRepo
from kivora.sync.queue import enqueue

router = APIRouter(
    prefix=PREFIX + "/{repository_id}/syncs", tags=["sync"], dependencies=[Depends(protect_write)]
)


class JobView(BaseModel):
    id: UUID
    repository_id: UUID
    trigger: str
    status: str
    attempts: int
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    available_at: datetime
    error: str | None
    rerun: bool


@router.post("", status_code=202, response_model=JobView)
async def manual(request: Request, db: DB, repo: ActiveRepo, owner: Owner) -> SyncJob:
    await enforce(request, "manual", owner.user_id)
    job = await enqueue(db, repo.id, "manual")
    await db.commit()
    return job


@router.get("", response_model=list[JobView])
async def history(
    db: DB,
    repo: ActiveRepo,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[SyncJob]:
    return list(
        await db.scalars(
            select(SyncJob)
            .where(SyncJob.repository_id == repo.id)
            .order_by(SyncJob.created_at.desc(), SyncJob.id)
            .limit(limit)
            .offset(offset)
        )
    )


@router.get("/{job_id}", response_model=JobView)
async def status(db: DB, repo: ActiveRepo, job_id: UUID) -> SyncJob:
    job = await db.scalar(
        select(SyncJob).where(SyncJob.repository_id == repo.id, SyncJob.id == job_id)
    )
    if not job:
        raise HTTPException(404, "Sync not found")
    return job
