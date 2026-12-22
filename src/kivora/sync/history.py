"""Cache the first history page, after the active repository dependency has run."""

import asyncio
from contextlib import suppress
from datetime import datetime
from typing import Literal
from uuid import UUID

from prometheus_client import Counter
from pydantic import BaseModel, TypeAdapter, ValidationError
from sqlalchemy import String, literal_column, select
from sqlalchemy.ext.asyncio import AsyncSession

from kivora.infrastructure.redis import Store, Unavailable
from kivora.models import Repository, SyncJob

hits = Counter("kivora_cache_reads", "Job history cache", ["result"])
TTL = 10
MAX_BYTES = 32768


class JobView(BaseModel):
    id: UUID
    repository_id: UUID
    trigger: str
    status: Literal["queued", "running", "retrying", "succeeded", "failed"]
    attempts: int
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    available_at: datetime
    error: str | None
    rerun: bool


page = TypeAdapter(list[JobView])


class JobHistory:
    def __init__(self, store: Store):
        self.store = store
        self.slots = asyncio.Semaphore(8)

    async def read(
        self, db: AsyncSession, repo: Repository, limit: int, offset: int
    ) -> list[JobView]:
        query = (
            select(SyncJob)
            .where(SyncJob.repository_id == repo.id)
            .order_by(SyncJob.created_at.desc(), SyncJob.id)
        )
        key = None
        version = None
        if offset == 0 and limit <= 25:
            # Only the latest job can change. xmin also changes on a lease update.
            version = (
                await db.execute(
                    query.with_only_columns(SyncJob.id, literal_column("xmin::text", String)).limit(
                        1
                    )
                )
            ).first()
            if version:
                key = f"jobs:{repo.workspace_id}:{repo.project_id}:{repo.id}:{version[0]}:{version[1]}:{limit}"
                with suppress(Unavailable):
                    raw = await self.store.get(key)
                    if raw:
                        try:
                            items = page.validate_json(raw) if len(raw) <= MAX_BYTES else []
                            if (
                                items
                                and len(items) <= limit
                                and items[0].id == version[0]
                                and all(j.repository_id == repo.id for j in items)
                            ):
                                hits.labels("hit").inc()
                                return items
                        except ValidationError:
                            pass
                        await self.store.delete(key)
                hits.labels("miss").inc()
        async with self.slots:
            rows = await db.scalars(query.limit(limit).offset(offset))
            items = [JobView.model_validate(row, from_attributes=True) for row in rows]
        if key and version and items and items[0].id == version[0]:
            data = page.dump_json(items)
            if len(data) <= MAX_BYTES:
                with suppress(Unavailable):
                    await self.store.put(key, data, TTL)
        return items
