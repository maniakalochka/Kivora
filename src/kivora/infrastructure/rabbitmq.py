import asyncio
import ssl
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal

import aio_pika
from aio_pika.abc import AbstractChannel, AbstractExchange
from pamqp.commands import Basic

from kivora.config import Settings
from kivora.events import SyncRequested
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
        result = await self.exchange.publish(
            message, routing_key=event.event_type, mandatory=True, timeout=self.timeout
        )
        if not isinstance(result, Basic.Ack):
            raise RuntimeError("unconfirmed")
