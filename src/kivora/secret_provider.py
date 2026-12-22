from dataclasses import dataclass, field
from enum import StrEnum
from typing import Annotated, Protocol
from uuid import UUID

from fastapi import Depends, Request
from pydantic import SecretStr


class SecretName(StrEnum):
    API_DB = "postgres/api"
    WORKER_DB = "postgres/worker"
    MIGRATE_DB = "postgres/migrate"
    REWRAP_DB = "postgres/rewrap"
    OUTBOX_DB = "postgres/outbox"
    GITHUB_KEY = "github/private-key"
    GITHUB_OAUTH = "github/oauth"
    GITHUB_WEBHOOK = "github/webhook"
    REDIS_API = "redis/api"
    REDIS_WORKER = "redis/worker"
    RATE_KEY = "redis/rate-key"
    RABBITMQ_PUBLISHER = "rabbitmq/publisher"
    RABBITMQ_WORKER = "rabbitmq/worker"
    RABBITMQ_ADMIN = "rabbitmq/admin"
    JWT_SIGNING = "jwt/signing"
    SYSTEM_LLM = "llm/system"


class SecretError(Exception):
    """Stable failures only. Never attach response bodies or original requests."""


class SecretUnavailable(SecretError):
    def __init__(self) -> None:
        super().__init__("secret_unavailable")


class SecretDenied(SecretError):
    def __init__(self) -> None:
        super().__init__("secret_denied")


class InvalidSecret(SecretError):
    def __init__(self) -> None:
        super().__init__("invalid_secret")


class Purpose(StrEnum):
    GITHUB_OAUTH = "github-oauth"
    GITHUB_PKCE = "github-pkce"
    GITLAB = "gitlab"
    BITBUCKET = "bitbucket"
    JIRA = "jira"
    SLACK = "slack"
    LLM = "llm"
    AGENT = "agent"


@dataclass(frozen=True)
class SecretContext:
    workspace_id: UUID
    purpose: Purpose
    subject: str = field(repr=False)


@dataclass(frozen=True)
class Ciphertext:
    value: str = field(repr=False)
    version: int


class SecretProvider(Protocol):
    async def read(self, name: SecretName) -> SecretStr: ...
    async def encrypt(self, context: SecretContext, value: SecretStr) -> Ciphertext: ...
    async def decrypt(self, context: SecretContext, value: str) -> SecretStr: ...
    async def rewrap(self, context: SecretContext, value: str) -> Ciphertext: ...


def get_provider(request: Request) -> SecretProvider:
    provider: SecretProvider = request.app.state.provider
    return provider


Provider = Annotated[SecretProvider, Depends(get_provider)]
