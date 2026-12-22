"""Deliver an existing event explicitly in service tests without an AMQP transport."""

from sqlalchemy import select

from kivora.events import Outcome, SyncRequested
from kivora.models import Outbox
from kivora.sync.queue import Claim
from kivora.sync.queue import claim as acquire
from kivora.worker import handle


async def latest(sessions):
    async with sessions() as db:
        return SyncRequested.from_row(
            await db.scalar(select(Outbox).order_by(Outbox.created_at.desc()))
        )


async def claim(sessions):
    result = await acquire(sessions, await latest(sessions))
    return result if isinstance(result, Claim) else None


async def run_once(sessions, gh):
    return await handle(sessions, gh, await latest(sessions)) != Outcome.DUPLICATE
