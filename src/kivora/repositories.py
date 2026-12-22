from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, PositiveInt
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from kivora.access import ActiveProject, Owner
from kivora.auth import Session, protect_write
from kivora.db import DB, now
from kivora.github.client import GitHubClient, GitHubError, parse
from kivora.github.connect import RemoteRepo
from kivora.limits import limit
from kivora.models import Catalog, Installation, Project, Repository
from kivora.secret_provider import Provider
from kivora.sync.queue import enqueue

PREFIX = "/workspaces/{workspace_id}/projects/{project_id}/repositories"
router = APIRouter(prefix=PREFIX, tags=["repositories"], dependencies=[Depends(protect_write)])


class Selection(BaseModel):
    installation_id: int = Field(gt=0, le=2**63 - 1)
    repository_ids: set[PositiveInt] = Field(min_length=1, max_length=100)


class RepositoryView(BaseModel):
    id: UUID
    project_id: UUID
    installation_id: int
    external_id: int
    full_name: str
    url: str
    default_branch: str | None
    active: bool
    created_at: datetime
    last_synced_at: datetime | None


async def find_repository(db: AsyncSession, project: Project, repository_id: UUID) -> Repository:
    repo = await db.scalar(
        select(Repository).where(
            Repository.project_id == project.id,
            Repository.workspace_id == project.workspace_id,
            Repository.id == repository_id,
            Repository.active.is_(True),
        )
    )
    if not repo:
        raise HTTPException(404, "Active repository not found")
    return repo


async def require_repo(db: DB, project: ActiveProject, repository_id: UUID) -> Repository:
    return await find_repository(db, project, repository_id)


ActiveRepo = Annotated[Repository, Depends(require_repo)]


@router.get("", response_model=list[RepositoryView])
async def repositories(db: DB, project: ActiveProject) -> list[Repository]:
    return list(
        await db.scalars(
            select(Repository)
            .where(Repository.project_id == project.id)
            .order_by(Repository.full_name)
        )
    )


@router.post("", response_model=list[RepositoryView])
async def bind(
    request: Request,
    body: Selection,
    db: DB,
    session: Session,
    owner: Owner,
    project: ActiveProject,
    gh: GitHubClient,
    provider: Provider,
) -> list[Repository]:
    await limit(request, "bind", session.user_id)
    catalog = await db.scalar(
        select(Catalog).where(
            Catalog.workspace_id == owner.workspace_id,
            Catalog.session_digest == session.digest,
            Catalog.installation_id == body.installation_id,
            Catalog.expires_at > now(),
        )
    )
    if catalog is None or not body.repository_ids.issubset({r["id"] for r in catalog.repositories}):
        raise HTTPException(403, "Repository not in authorized selection")
    await db.commit()
    # The user's access may have changed since the OAuth callback.
    user_token = await provider.decrypt(catalog.binding(), catalog.ciphertext)
    pending = set(body.repository_ids)
    async for page in gh.pages(
        f"/user/installations/{body.installation_id}/repositories",
        user_token.get_secret_value(),
        key="repositories",
    ):
        pending.difference_update(parse(RemoteRepo, item).id for item in page)
        if not pending:
            break
    if pending:
        raise GitHubError("access_denied")
    token = await gh.installation_token(body.installation_id, sorted(body.repository_ids))
    accessible = {}
    async for page in gh.pages("/installation/repositories", token, key="repositories"):
        for item in page:
            repo = parse(RemoteRepo, item)
            accessible[repo.id] = repo
    if not body.repository_ids.issubset(accessible):
        raise GitHubError("access_denied")
    # A removal webhook, logout or expiry can invalidate the catalog during the HTTP calls.
    current = await db.scalar(
        select(Catalog)
        .where(
            Catalog.workspace_id == owner.workspace_id,
            Catalog.session_digest == session.digest,
            Catalog.installation_id == body.installation_id,
            Catalog.expires_at == catalog.expires_at,
            Catalog.expires_at > now(),
        )
        .with_for_update()
    )
    if not current:
        raise HTTPException(403, "Selection expired or revoked")
    await db.execute(
        insert(Installation)
        .values(
            workspace_id=owner.workspace_id,
            installation_id=catalog.installation_id,
            account=catalog.account,
            account_type=catalog.account_type,
        )
        .on_conflict_do_update(
            index_elements=["workspace_id", "installation_id"],
            set_={"account": catalog.account, "account_type": catalog.account_type},
        )
    )
    result = []
    for external_id in sorted(body.repository_ids):
        remote = accessible[external_id]
        stmt = insert(Repository).values(
            workspace_id=project.workspace_id,
            project_id=project.id,
            installation_id=catalog.installation_id,
            external_id=remote.id,
            full_name=remote.full_name,
            url=remote.html_url,
            default_branch=remote.default_branch,
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=["project_id", "external_id"],
            set_={
                "active": True,
                "installation_id": catalog.installation_id,
                "full_name": remote.full_name,
                "url": remote.html_url,
                "default_branch": remote.default_branch,
            },
        )
        saved = (await db.scalars(stmt.returning(Repository))).one()
        await enqueue(db, saved.id, "initial")
        result.append(saved)
    await db.commit()
    return result
