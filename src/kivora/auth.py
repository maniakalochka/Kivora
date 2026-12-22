import asyncio
import hashlib
import secrets
from datetime import timedelta
from typing import Annotated
from uuid import UUID

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, EmailStr, Field, SecretStr
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from kivora.config import Settings
from kivora.db import DB, now
from kivora.limits import limit
from kivora.models import Login, User

COOKIE = "kivora_session"
hasher = PasswordHasher()
dummy_hash = hasher.hash(secrets.token_urlsafe(32))


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def settings(request: Request) -> Settings:
    config: Settings = request.app.state.settings
    return config


Config = Annotated[Settings, Depends(settings)]


def protect_write(request: Request, x_kivora: Annotated[str | None, Header()] = None) -> None:
    # Non-simple requests require a preflight. Cross-origin CORS is disabled.
    if request.method not in {"GET", "HEAD"} and x_kivora != "1":
        raise HTTPException(403, "X-Kivora: 1 required")


router = APIRouter(prefix="/auth", tags=["auth"], dependencies=[Depends(protect_write)])


class Credentials(BaseModel):
    email: EmailStr
    password: SecretStr = Field(min_length=12, max_length=256)


class UserView(BaseModel):
    id: UUID
    email: str


async def current_login(db: DB, request: Request) -> Login:
    token = request.cookies.get(COOKIE, "")
    login = await db.scalar(
        select(Login).where(Login.digest == digest(token), Login.expires_at > now())
    )
    if login is None:
        raise HTTPException(401, "Session missing or expired")
    # Release the connection before services open a fresh transaction or call GitHub.
    await db.commit()
    await limit(request, "user", login.user_id)
    return login


Session = Annotated[Login, Depends(current_login)]


async def start_session(db: DB, user: User, config: Settings, response: Response) -> User:
    token = secrets.token_urlsafe(32)
    lifetime = timedelta(hours=config.session_hours)
    db.add(Login(user_id=user.id, digest=digest(token), expires_at=now() + lifetime))
    await db.commit()
    response.set_cookie(
        COOKIE,
        token,
        httponly=True,
        secure=config.public_url.startswith("https://"),
        samesite="lax",
        max_age=int(lifetime.total_seconds()),
    )
    return user


@router.post("/register", status_code=201, response_model=UserView)
async def register(
    body: Credentials, db: DB, config: Config, response: Response, request: Request
) -> User:
    async with request.app.state.hash_slots:
        password_hash = await asyncio.to_thread(hasher.hash, body.password.get_secret_value())
    user = await db.scalar(
        insert(User)
        .values(email=body.email.casefold(), password_hash=password_hash)
        .on_conflict_do_nothing()
        .returning(User)
    )
    if user is None:
        raise HTTPException(409, "Email already registered")
    return await start_session(db, user, config, response)


@router.post("/login", response_model=UserView)
async def login(
    body: Credentials, db: DB, config: Config, response: Response, request: Request
) -> User:
    await limit(request, "identity", request.state.ip + "|" + body.email.casefold())
    user = await db.scalar(select(User).where(User.email == body.email.casefold()))
    password_hash = user.password_hash if user else dummy_hash
    await db.commit()
    async with request.app.state.hash_slots:
        try:
            await asyncio.to_thread(hasher.verify, password_hash, body.password.get_secret_value())
        except VerificationError:
            raise HTTPException(401, "Invalid credentials") from None
    if not user:
        raise HTTPException(401, "Invalid credentials")
    return await start_session(db, user, config, response)


@router.get("/me", response_model=UserView)
async def me(db: DB, session: Session) -> User:
    return (await db.scalars(select(User).where(User.id == session.user_id))).one()


@router.post("/logout", status_code=204)
async def logout(db: DB, session: Session, response: Response) -> None:
    await db.delete(session)
    await db.commit()
    response.delete_cookie(COOKIE)
