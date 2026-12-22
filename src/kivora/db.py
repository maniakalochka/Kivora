from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy import URL, DateTime, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from kivora.config import Settings
from kivora.secret_provider import SecretName, SecretProvider


def now() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    type_annotation_map = {datetime: DateTime(timezone=True)}


type Sessions = async_sessionmaker[AsyncSession]


def engine_for(settings: Settings, provider: SecretProvider, role: str) -> AsyncEngine:
    secret = SecretName(f"postgres/{role}")

    async def password() -> str:
        return (await provider.read(secret)).get_secret_value()

    url = URL.create(
        "postgresql+asyncpg",
        username=f"kivora_{role}",
        host=settings.db_host,
        port=settings.db_port,
        database=settings.db_name,
    )
    return create_async_engine(
        url,
        connect_args={"password": password, "timeout": 3},
        pool_timeout=3,
        hide_parameters=True,
        pool_pre_ping=True,
    )


@asynccontextmanager
async def database(
    settings: Settings, provider: SecretProvider, role: str
) -> AsyncIterator[Sessions]:
    engine = engine_for(settings, provider, role)
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


async def session(request: Request) -> AsyncIterator[AsyncSession]:
    factory: Sessions = request.app.state.sessions
    async with factory() as db:
        yield db


DB = Annotated[AsyncSession, Depends(session)]
