from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy import DateTime
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from kivora.config import Settings


def now() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    type_annotation_map = {datetime: DateTime(timezone=True)}


type Sessions = async_sessionmaker[AsyncSession]


def database(settings: Settings) -> Sessions:
    engine = create_async_engine(
        settings.database_url.get_secret_value(), hide_parameters=True, pool_pre_ping=True
    )
    return async_sessionmaker(engine, expire_on_commit=False)


async def session(request: Request) -> AsyncIterator[AsyncSession]:
    factory: Sessions = request.app.state.sessions
    async with factory() as db:
        yield db


DB = Annotated[AsyncSession, Depends(session)]
