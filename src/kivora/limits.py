"""Token buckets. Use Redis time and keep all decisions for one key atomic."""

import hmac
from uuid import UUID

from fastapi import HTTPException, Request
from prometheus_client import Counter
from pydantic import BaseModel, ConfigDict, Field, PositiveInt, SecretStr

from kivora.infrastructure import telemetry
from kivora.infrastructure.redis import Store

SCRIPT = """
local time = redis.call('TIME')
local now = tonumber(time[1]) * 1000 + math.floor(tonumber(time[2]) / 1000)
local capacity = tonumber(ARGV[1])
local window = tonumber(ARGV[2]) * 1000
local updated = tonumber(redis.call('HGET', KEYS[1], 'updated')) or now
local credit = tonumber(redis.call('HGET', KEYS[1], 'credit')) or capacity * window
credit = math.min(capacity * window, credit + math.max(0, now - updated) * capacity)
local wait = 0
if credit >= window then
  credit = credit - window
else
  wait = math.ceil((window - credit) / (capacity * 1000))
end
redis.call('HSET', KEYS[1], 'updated', now, 'credit', credit)
redis.call('PEXPIRE', KEYS[1], window)
return wait
"""
blocked = Counter("kivora_rate_limited", "Requests over budget", ["operation"])


class Limits(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    window: int = Field(60, ge=1, le=86400)
    public: PositiveInt = 2400
    user: PositiveInt = 1800
    workspace: PositiveInt = 3600
    login: PositiveInt = 30
    identity: PositiveInt = 6
    registration: PositiveInt = Field(5, alias="register")
    recovery: PositiveInt = 3
    confirmation: PositiveInt = 5
    oauth: PositiveInt = 12
    bind: PositiveInt = 8
    manual: PositiveInt = 12
    file: PositiveInt = 20
    diff: PositiveInt = 10


class Limiter:
    def __init__(self, store: Store, key: SecretStr, limits: Limits):
        self.store = store
        self.key = key
        self.limits = limits

    async def check(self, operation: str, subject: str | UUID, correlation_id: UUID) -> None:
        digest = hmac.digest(
            self.key.get_secret_value().encode(), f"{operation}:{subject}".encode(), "sha256"
        ).hex()
        wait = await self.store.evaluate(
            SCRIPT, operation + ":" + digest, getattr(self.limits, operation), self.limits.window
        )
        if wait:
            blocked.labels(operation).inc()
            telemetry.log(
                "rate_limited", operation=operation, correlation_id=correlation_id, retry_after=wait
            )
            raise HTTPException(
                429,
                {"code": "rate_limit_exceeded", "retry_after": wait},
                headers={"Retry-After": str(wait)},
            )


async def limit(request: Request, operation: str, subject: str | UUID) -> None:
    limiter: Limiter = request.app.state.limiter
    await limiter.check(operation, subject, request.state.correlation_id)
