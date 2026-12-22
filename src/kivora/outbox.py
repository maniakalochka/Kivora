import asyncio
from datetime import timedelta

from sqlalchemy import func, select

from kivora.config import Settings
from kivora.db import Sessions, database, now
from kivora.events import Publisher, SyncRequested
from kivora.infrastructure import telemetry
from kivora.infrastructure.openbao import openbao
from kivora.infrastructure.process import Process
from kivora.infrastructure.rabbitmq import RabbitPublisher, channel
from kivora.models import Outbox
from kivora.secret_provider import SecretName


async def dispatch(sessions: Sessions, publisher: Publisher) -> bool:
    # One row per transaction. The publish timeout bounds lock duration.
    async with sessions.begin() as db:
        row = await db.scalar(
            select(Outbox)
            .where(Outbox.published_at.is_(None), Outbox.available_at <= now())
            .order_by(Outbox.available_at, Outbox.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if not row:
            return False
        row.attempts += 1
        fields = dict(
            event_id=row.id,
            job_id=row.aggregate_id,
            correlation_id=row.aggregate_id,
            attempt=row.attempts,
        )
        try:
            await publisher.publish(SyncRequested.from_row(row))
        except Exception as exc:
            row.last_error = "publish_failed"
            row.available_at = now() + timedelta(seconds=min(60, 2 ** min(row.attempts, 6)))
            telemetry.errors.labels("publish").inc()
            telemetry.log("publish_retry", error=type(exc).__name__, **fields)
        else:
            row.published_at = now()
            row.last_error = None
            telemetry.published.inc()
            telemetry.log("published", **fields)
    return True


async def main() -> None:
    settings = Settings()
    process = Process()
    async with (
        openbao(settings, "outbox") as provider,
        database(settings, provider, "outbox") as sessions,
    ):

        async def serve() -> None:
            async with channel(settings, provider, "publisher") as current:
                exchange = await current.get_exchange("events", ensure=False)
                publisher = RabbitPublisher(exchange, settings.rabbitmq_timeout)
                process.connected = True
                while not process.stop.is_set():
                    if current.is_closed:
                        raise ConnectionError
                    if not await dispatch(sessions, publisher):
                        await process.pause(settings.outbox_poll_seconds)

        async def measure() -> None:
            while not process.stop.is_set():
                try:
                    async with sessions() as db:
                        count = await db.scalar(
                            select(func.count())
                            .select_from(Outbox)
                            .where(Outbox.published_at.is_(None))
                        )
                        telemetry.backlog.set(count or 0)
                except Exception:
                    telemetry.errors.labels("backlog").inc()
                await process.pause(10)

        async with asyncio.TaskGroup() as group:
            group.create_task(measure())
            await process.run(settings, sessions, provider, SecretName.RABBITMQ_PUBLISHER, serve)


if __name__ == "__main__":
    asyncio.run(main())
