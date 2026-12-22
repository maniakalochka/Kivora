import asyncio
import ssl
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal

import aio_pika
from aio_pika.abc import AbstractChannel, AbstractExchange, AbstractIncomingMessage
from pamqp.commands import Basic
from pydantic import ValidationError

from kivora.config import Settings
from kivora.events import Handler, Outcome, SyncRequested
from kivora.infrastructure import telemetry
from kivora.infrastructure.process import Process
from kivora.secret_provider import SecretName, SecretProvider


@asynccontextmanager
async def channel(
    settings: Settings, provider: SecretProvider, role: Literal["publisher", "worker"]
) -> AsyncIterator[AbstractChannel]:
    password = await provider.read(SecretName("rabbitmq/" + role))
    tls = settings.service_tls
    context = (
        await asyncio.to_thread(ssl.create_default_context, cafile=settings.openbao_ca)
        if tls
        else None
    )
    connection = await aio_pika.connect(
        host=settings.rabbitmq_host,
        port=settings.rabbitmq_port or (5671 if tls else 5672),
        login=role,
        password=password.get_secret_value(),
        virtualhost="kivora",
        ssl=tls,
        ssl_context=context,
        heartbeat=settings.rabbitmq_heartbeat,
        timeout=settings.rabbitmq_timeout,
    )
    async with connection:
        async with asyncio.timeout(settings.rabbitmq_timeout):
            current = await connection.channel(
                publisher_confirms=role == "publisher", on_return_raises=role == "publisher"
            )
        async with current:
            yield current


class RabbitPublisher:
    def __init__(self, exchange: AbstractExchange, timeout: float):
        self.exchange = exchange
        self.timeout = timeout

    async def publish(self, event: SyncRequested) -> None:
        message = aio_pika.Message(
            event.model_dump_json().encode(),
            content_type="application/json",
            message_id=str(event.event_id),
            correlation_id=str(event.job_id),
            delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
        )
        async with asyncio.timeout(self.timeout):
            result = await self.exchange.publish(
                message, routing_key=event.event_type, mandatory=True, timeout=self.timeout
            )
        if not isinstance(result, Basic.Ack):
            raise RuntimeError("unconfirmed")


async def deliver(message: AbstractIncomingMessage, handler: Handler) -> None:
    try:
        event = SyncRequested.model_validate_json(message.body)
    except ValidationError:
        telemetry.log("dlq", reason="invalid_message")
        telemetry.errors.labels("invalid_message").inc()
        await message.reject(requeue=False)
        return
    fields = dict(event_id=event.event_id, job_id=event.job_id, correlation_id=event.job_id)
    telemetry.log("processing", redelivered=message.redelivered, **fields)
    with telemetry.duration.time():
        result = await handler(event)
    telemetry.processed.labels(result).inc()
    if result == Outcome.DEAD:
        telemetry.errors.labels("dead").inc()
        telemetry.log("dlq", **fields)
        await message.reject(requeue=False)
    else:
        if result == Outcome.RETRY:
            telemetry.retries.inc()
        telemetry.log(result, **fields)
        await message.ack()


async def consume(
    settings: Settings, provider: SecretProvider, process: Process, handler: Handler
) -> None:
    # Prefetch bounds the number of outstanding deliveries including those waiting for a slot.
    slots = asyncio.Semaphore(settings.worker_concurrency)
    active: set[asyncio.Task[None]] = set()
    failed = asyncio.Event()

    async def receive(message: AbstractIncomingMessage) -> None:
        task = asyncio.current_task()
        assert task is not None
        active.add(task)
        try:
            async with slots:
                if not process.stop.is_set() and not failed.is_set():
                    await deliver(message, handler)
        except Exception as exc:
            telemetry.log("delivery_interrupted", error=type(exc).__name__)
            failed.set()  # Channel closure returns all unacknowledged messages.
        finally:
            active.discard(task)

    async with channel(settings, provider, "worker") as current:
        async with asyncio.timeout(settings.rabbitmq_timeout):
            await current.set_qos(prefetch_count=settings.worker_prefetch)
            queue = await current.get_queue("sync", ensure=False)
            tag = await queue.consume(receive, no_ack=False)
        process.connected = True
        try:
            while not process.stop.is_set():
                if failed.is_set() or current.is_closed:
                    raise ConnectionError
                await process.pause(0.5)
            await queue.cancel(tag, timeout=settings.rabbitmq_timeout)
            if active:
                await asyncio.wait(active, timeout=25)
        finally:
            process.connected = False
            for task in active:
                task.cancel()
            await asyncio.gather(*active, return_exceptions=True)
