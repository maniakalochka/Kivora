import base64
import hashlib
import secrets
from datetime import datetime, timedelta
from typing import Annotated, Literal
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import delete, select

from kivora.access import Owner, membership, require_owner
from kivora.auth import Config, Session, digest, protect_write
from kivora.db import DB, now
from kivora.github.client import GitHubClient, GitHubError, Object, parse
from kivora.limits import limit
from kivora.models import Catalog, ConnectState, Installation
from kivora.secret_provider import InvalidSecret, Provider

router = APIRouter(tags=["github"], dependencies=[Depends(protect_write)])
TTL = timedelta(minutes=10)
PREFIX = "/workspaces/{workspace_id}/github"
InstallationId = Annotated[int, Query(gt=0, le=2**63 - 1)]


class Account(BaseModel):
    login: str
    type: Literal["Organization", "User"]


class RemoteInstallation(BaseModel):
    id: int
    app_id: int
    account: Account
    suspended_at: datetime | None = None


class RemoteRepo(BaseModel):
    id: int
    full_name: str = Field(pattern=r"^[a-zA-Z0-9._-]+/[a-zA-Z0-9._-]+$")
    html_url: str
    default_branch: str | None = None


class InstallationView(BaseModel):
    installation_id: int
    account: str
    account_type: str


class CatalogView(InstallationView):
    repositories: list[RemoteRepo]
    expires_at: datetime


async def authorize(
    db: DB,
    session: Session,
    owner: Owner,
    config: Config,
    provider: Provider,
    installation_id: int | None,
) -> str:
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    )
    flow = ConnectState(
        digest=digest(state),
        session_digest=session.digest,
        workspace_id=owner.workspace_id,
        installation_id=installation_id,
        expires_at=now() + TTL,
    )
    sealed = await provider.encrypt(flow.binding(), SecretStr(verifier))
    flow.ciphertext = sealed.value
    flow.key_version = sealed.version
    db.add(flow)
    await db.commit()
    return "https://github.com/login/oauth/authorize?" + urlencode(
        {
            "client_id": config.github_client_id,
            "state": state,
            "redirect_uri": config.public_url.rstrip("/") + "/github/callback",
            "code_challenge_method": "S256",
            "code_challenge": challenge,
        }
    )


@router.post(PREFIX + "/connect")
async def start(
    request: Request,
    db: DB,
    session: Session,
    owner: Owner,
    config: Config,
    provider: Provider,
    existing: bool = False,
    installation_id: InstallationId | None = None,
) -> dict[str, str]:
    await limit(request, "oauth", session.user_id)
    if not (config.github_app_slug and config.github_app_id and config.github_client_id):
        raise GitHubError("app_not_configured")
    if existing or installation_id is not None:
        return {"url": await authorize(db, session, owner, config, provider, installation_id)}
    state = secrets.token_urlsafe(32)
    db.add(
        ConnectState(
            digest=digest(state),
            workspace_id=owner.workspace_id,
            session_digest=session.digest,
            expires_at=now() + TTL,
        )
    )
    await db.commit()
    return {
        "url": f"https://github.com/apps/{config.github_app_slug}/installations/new?state={state}"
    }


async def consume(db: DB, session: Session, state: str, *, oauth: bool) -> ConnectState:
    query = delete(ConnectState).where(
        ConnectState.digest == digest(state),
        ConnectState.session_digest == session.digest,
        ConnectState.expires_at > now(),
        ConnectState.ciphertext.is_not(None) if oauth else ConnectState.ciphertext.is_(None),
    )
    result = await db.scalar(query.returning(ConnectState))
    if result is None:
        raise HTTPException(400, "Invalid or expired connection state")
    await db.commit()
    return result


@router.get("/github/setup")
async def setup(
    db: DB,
    session: Session,
    config: Config,
    provider: Provider,
    state: str,
    installation_id: InstallationId,
) -> RedirectResponse:
    flow = await consume(db, session, state, oauth=False)
    owner = require_owner(await membership(db, session.user_id, flow.workspace_id))
    return RedirectResponse(
        await authorize(db, session, owner, config, provider, installation_id), 303
    )


@router.get("/github/callback", response_model=list[CatalogView])
async def callback(
    request: Request,
    db: DB,
    session: Session,
    config: Config,
    gh: GitHubClient,
    provider: Provider,
    state: str,
    code: str,
) -> list[Catalog]:
    await limit(request, "oauth", session.user_id)
    flow = await consume(db, session, state, oauth=True)
    require_owner(await membership(db, session.user_id, flow.workspace_id))
    await limit(request, "workspace", flow.workspace_id)
    await db.commit()
    if not flow.ciphertext:
        raise InvalidSecret()
    verifier = await provider.decrypt(flow.binding(), flow.ciphertext)
    token = await gh.exchange(code, verifier.get_secret_value())
    accounts = []
    async for page in gh.pages("/user/installations", token, key="installations"):
        for item in page:
            if flow.installation_id is not None and item.get("id") != flow.installation_id:
                continue
            if item.get("app_id") != config.github_app_id or item.get("suspended_at"):
                continue
            accounts.append(parse(RemoteInstallation, item))
    if not accounts:
        raise HTTPException(403, "No matching GitHub installation for this user and app")
    catalogs = []
    for account in accounts:
        repos: list[Object] = []
        async for page in gh.pages(
            f"/user/installations/{account.id}/repositories", token, key="repositories"
        ):
            repos.extend(parse(RemoteRepo, item).model_dump() for item in page)
        catalog = Catalog(
            workspace_id=flow.workspace_id,
            session_digest=session.digest,
            installation_id=account.id,
            account=account.account.login,
            account_type=account.account.type,
            repositories=repos,
            expires_at=now() + TTL,
        )
        sealed = await provider.encrypt(catalog.binding(), SecretStr(token))
        catalog.ciphertext = sealed.value
        catalog.key_version = sealed.version
        catalogs.append(catalog)
    # The encrypted user token expires with this session's selection.
    await db.execute(
        delete(Catalog).where(
            Catalog.workspace_id == flow.workspace_id, Catalog.session_digest == session.digest
        )
    )
    db.add_all(catalogs)
    await db.commit()
    return catalogs


@router.get(PREFIX + "/available", response_model=list[CatalogView])
async def available(db: DB, session: Session, owner: Owner) -> list[Catalog]:
    return list(
        await db.scalars(
            select(Catalog).where(
                Catalog.workspace_id == owner.workspace_id,
                Catalog.session_digest == session.digest,
                Catalog.expires_at > now(),
            )
        )
    )


@router.get(PREFIX + "/installations", response_model=list[InstallationView])
async def installations(db: DB, owner: Owner) -> list[Installation]:
    return list(
        await db.scalars(
            select(Installation).where(Installation.workspace_id == owner.workspace_id)
        )
    )
