"""A bounded connection pool per process. Never replay a possibly committed Lua operation."""

import asyncio
from collections.abc import AsyncIterator, Awaitable
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Literal, Protocol, cast

from prometheus_client import Counter
from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from redis.exceptions import RedisError

from kivora.infrastructure import telemetry
from kivora.secret_provider import SecretName, SecretProvider

if TYPE_CHECKING:
    from kivora.config import Settings

operations = Counter("kivora_redis_operations", "Redis commands", ["command", "result"])
PREFIX = "kivora:v1:"


class Unavailable(Exception):
    pass


class Store(Protocol):
    async def ping(self) -> None: ...
    async def get(self, key: str) -> bytes | None: ...
    async def put(self, key: str, data: bytes, ttl: int) -> None: ...
    async def delete(self, key: str) -> None: ...
    async def evaluate(self, script: str, key: str, capacity: int, window: int) -> int: ...


class RedisStore:
    def __init__(self, client: Redis, timeout: float):
        self.timeout = timeout
        self.client = client

    async def _execute[T](self, operation: str, call: Awaitable[T]) -> T:
        try:
            async with asyncio.timeout(self.timeout):
                result = await call
        except (RedisError, TimeoutError, OSError) as exc:
            operations.labels(operation, "failed").inc()
            telemetry.errors.labels("redis").inc()
            telemetry.log("redis_unavailable", command=operation, error=type(exc).__name__)
            raise Unavailable from None
        operations.labels(operation, "ok").inc()
        return result

    async def ping(self) -> None:
        await self._execute("ping", cast(Awaitable[bool], self.client.ping()))

    async def get(self, key: str) -> bytes | None:
        data = await self._execute("get", self.client.get(PREFIX + "cache:" + key))
        return data if isinstance(data, bytes) else None

    async def put(self, key: str, data: bytes, ttl: int) -> None:
        await self._execute("set", self.client.set(PREFIX + "cache:" + key, data, ex=ttl))

    async def delete(self, key: str) -> None:
        await self._execute("del", self.client.delete(PREFIX + "cache:" + key))

    async def evaluate(self, script: str, key: str, capacity: int, window: int) -> int:
        return int(
            await self._execute(
                "eval",
                cast(
                    Awaitable[int],
                    self.client.eval(script, 1, PREFIX + "limit:" + key, capacity, window),
                ),
            )
        )


@asynccontextmanager
async def redis_store(
    config: Settings, provider: SecretProvider, role: Literal["api", "worker"]
) -> AsyncIterator[Store]:
    password = await provider.read(SecretName("redis/" + role))
    tls = config.service_tls
    async with Redis(
        host=config.redis_host,
        port=config.redis_port or (6380 if tls else 6379),
        username=role,
        password=password.get_secret_value(),
        ssl=tls,
        ssl_ca_certs=str(config.openbao_ca) if config.openbao_ca else None,
        ssl_check_hostname=True,
        protocol=2,
        max_connections=config.redis_connections,
        socket_connect_timeout=config.redis_timeout,
        socket_timeout=config.redis_timeout,
        retry=Retry(NoBackoff(), 0),
    ) as client:
        yield RedisStore(client, config.redis_timeout)
