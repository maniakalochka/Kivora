from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    database_url: SecretStr = SecretStr("postgresql+asyncpg://kivora:kivora@localhost:5432/kivora")
    public_url: str = "http://localhost:8000"
    frontend_url: str = ""
    session_hours: int = Field(default=24, ge=1, le=720)
    github_app_slug: str = ""
    github_app_id: int = 0
    github_client_id: str = ""
    github_client_secret: SecretStr = SecretStr("")
    github_private_key_file: Path | None = None
    github_webhook_secret: SecretStr = SecretStr("")
    github_api_version: str = "2026-03-10"
    worker_poll_seconds: float = Field(2, gt=0)
