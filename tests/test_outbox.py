import asyncio
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select, update

from kivora.db import now
from kivora.events import SyncRequested
from kivora.models import Outbox, SyncJob
from kivora.outbox import dispatch
from kivora.sync.queue import enqueue


async def test_rollback_and_coalescing(repository, sessions):
    async with sessions() as db:
        job = (await db.scalars(select(SyncJob))).one()
        await enqueue(db, job.repository_id, "webhook")
        assert (await db.scalars(select(Outbox))).one().aggregate_id == job.id
        job.status = "succeeded"
        await db.flush()
        other = await enqueue(db, job.repository_id, "manual")
        assert len((await db.scalars(select(Outbox))).all()) == 2
        other_id = other.id
        await db.rollback()
        assert await db.get(SyncJob, other_id) is None
        assert (await db.scalars(select(Outbox))).one()


async def test_confirm_gap_and_concurrency(repository, sessions):
    entered, wait = asyncio.Event(), asyncio.Event()
    seen = []

    async def publish(event):
        seen.append(event)
        entered.set()
        await wait.wait()

    publisher = AsyncMock()
    publisher.publish.side_effect = publish
    first = asyncio.create_task(dispatch(sessions, publisher))
    await asyncio.wait_for(entered.wait(), 2)
    assert not await dispatch(sessions, publisher)
    first.cancel()  # Broker has accepted the message, but no database commit.
    with pytest.raises(asyncio.CancelledError):
        await first
    publisher.publish.side_effect = ConnectionError("redact")
    assert await dispatch(sessions, publisher)
    async with sessions.begin() as db:
        row = (await db.scalars(select(Outbox))).one()
        assert row.last_error == "publish_failed" and row.published_at is None
        assert row.available_at > now()
        await db.execute(update(Outbox).values(available_at=now()))
    publisher.publish.side_effect = publish
    wait.set()
    assert await dispatch(sessions, publisher)
    assert seen[0] == seen[1] == SyncRequested.model_validate_json(seen[1].model_dump_json())
    assert not await dispatch(sessions, publisher)
