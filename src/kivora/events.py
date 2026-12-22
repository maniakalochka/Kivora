"""Versioned wire contracts. Never serialize ORM entities or arbitrary payloads."""

from enum import StrEnum
from typing import Literal, Protocol
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict
from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from kivora.models import Outbox, Repository, SyncJob

SYNC = "repository.sync.requested"


class SyncRequested(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    event_type: Literal["repository.sync.requested"]
    schema_version: Literal[1]
    event_id: UUID
    workspace_id: UUID
    project_id: UUID
    repository_id: UUID
    job_id: UUID
    occurred_at: AwareDatetime

    @classmethod
    def from_row(cls, row: Outbox) -> SyncRequested:
        return cls.model_validate(
            dict(
                event_type=row.event_type,
                schema_version=row.schema_version,
                event_id=row.id,
                workspace_id=row.workspace_id,
                project_id=UUID(row.payload["project_id"]),
                repository_id=UUID(row.payload["repository_id"]),
                job_id=row.aggregate_id,
                occurred_at=row.created_at,
            )
        )


class Outcome(StrEnum):
    SUCCEEDED = "succeeded"
    DEAD = "dead"
    RETRY = "retry"
    DUPLICATE = "duplicate"
    DEFERRED = "deferred"


class Handler(Protocol):
    async def __call__(self, event: SyncRequested) -> Outcome: ...


class Publisher(Protocol):
    async def publish(self, event: SyncRequested) -> None: ...


async def record(db: AsyncSession, job: SyncJob) -> None:
    repo = await db.get_one(Repository, job.repository_id)
    await db.execute(
        insert(Outbox)
        .values(
            event_type=SYNC,
            schema_version=1,
            workspace_id=repo.workspace_id,
            aggregate_id=job.id,
            payload={"project_id": str(repo.project_id), "repository_id": str(repo.id)},
            created_at=job.created_at,
            available_at=job.available_at,
        )
        .on_conflict_do_nothing(index_elements=["event_type", "aggregate_id"])
    )


async def reschedule(db: AsyncSession, job: SyncJob) -> None:
    # A duplicate arriving while an owner is alive must leave a recovery delivery.
    await db.execute(
        update(Outbox)
        .where(Outbox.aggregate_id == job.id, Outbox.event_type == SYNC)
        .values(published_at=None, available_at=job.lease_until or job.available_at)
    )
