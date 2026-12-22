from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request
from pydantic import AwareDatetime

from kivora.access import Member
from kivora.auth import Session
from kivora.context import History, Kind, ProjectContext
from kivora.db import DB
from kivora.github.client import GitHubClient
from kivora.github.content import Patch, Source
from kivora.limits import limit as enforce
from kivora.repositories import PREFIX, ActiveRepo

router = APIRouter(tags=["changes"])


@router.get("/workspaces/{workspace_id}/projects/{project_id}/changes")
async def history(
    request: Request,
    db: DB,
    session: Session,
    member: Member,
    gh: GitHubClient,
    workspace_id: UUID,
    project_id: UUID,
    since: AwareDatetime | None = None,
    until: AwareDatetime | None = None,
    kind: Kind | None = None,
    repository_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> History:
    await db.commit()
    context = ProjectContext(
        request.app.state.sessions, gh, session.user_id, workspace_id, project_id
    )
    return await context.changes(
        since=since, until=until, kind=kind, repository_id=repository_id, limit=limit, offset=offset
    )


@router.get(PREFIX + "/{repository_id}/file")
async def read_file(
    request: Request,
    db: DB,
    session: Session,
    gh: GitHubClient,
    repo: ActiveRepo,
    path: Annotated[str, Query(min_length=1, max_length=1024)],
    ref: Annotated[str | None, Query(max_length=256)] = None,
) -> Source[str]:
    await enforce(request, "file", session.user_id)
    await db.commit()
    context = ProjectContext(
        request.app.state.sessions, gh, session.user_id, repo.workspace_id, repo.project_id
    )
    return await context.file(repo.id, path, ref)


@router.get(PREFIX + "/{repository_id}/pulls/{number}/diff")
async def read_diff(
    request: Request, db: DB, session: Session, gh: GitHubClient, repo: ActiveRepo, number: int
) -> Source[list[Patch]]:
    await enforce(request, "diff", session.user_id)
    await db.commit()
    context = ProjectContext(
        request.app.state.sessions, gh, session.user_id, repo.workspace_id, repo.project_id
    )
    return await context.diff(repo.id, number)
