from pathlib import Path
from typing import Literal, Self
from urllib.parse import urlsplit

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from kivora.limits import Limits


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    deployment_mode: Literal["self-hosted", "cloud"] = "self-hosted"
    environment: Literal["development", "production"] = "development"
    db_host: str = "127.0.0.1"
    db_port: int = Field(5432, ge=1, le=65535)
    db_name: str = "kivora"
    openbao_url: str = "http://127.0.0.1:8200"
    openbao_ca: Path | None = None
    openbao_identity_dir: Path | None = None
    openbao_timeout: float = Field(5, gt=0, le=60)
    openbao_retries: int = Field(2, ge=0, le=4)
    public_url: str = "http://localhost:8000"
    frontend_url: str = ""
    session_hours: int = Field(default=24, ge=1, le=720)
    github_app_slug: str = ""
    github_app_id: int = 0
    github_client_id: str = ""
    github_api_version: str = "2026-03-10"
    rate_limits: Limits = Field(default_factory=Limits)
    redis_host: str = "127.0.0.1"
    redis_port: int | None = Field(None, ge=1, le=65535)
    redis_timeout: float = Field(0.5, gt=0, le=5)
    redis_connections: int = Field(32, ge=1, le=256)
    rabbitmq_host: str = "127.0.0.1"
    rabbitmq_port: int | None = Field(None, ge=1, le=65535)
    rabbitmq_timeout: float = Field(5, gt=0, le=30)
    rabbitmq_heartbeat: int = Field(30, ge=5, le=300)
    outbox_poll_seconds: float = Field(1, gt=0, le=60)
    probe_port: int = Field(9000, ge=1, le=65535)
    worker_concurrency: int = Field(2, ge=1, le=32)
    worker_prefetch: int = Field(4, ge=1, le=128)

    @property
    def service_tls(self) -> bool:
        return self.environment == "production" or self.deployment_mode == "cloud"

    @model_validator(mode="after")
    def validate_endpoint(self) -> Self:
        url = urlsplit(self.openbao_url)
        if (
            not url.hostname
            or url.username is not None
            or url.path not in ("", "/")
            or url.query
            or url.fragment
        ):
            raise ValueError("Expected a plain OpenBao origin")
        if url.scheme != "https" and not (
            self.environment == "development"
            and self.deployment_mode == "self-hosted"
            and url.scheme == "http"
            and url.hostname in {"localhost", "127.0.0.1", "::1", "openbao"}
        ):
            raise ValueError("OpenBao requires TLS")
        return self
