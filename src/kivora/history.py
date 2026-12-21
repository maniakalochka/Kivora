from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request
from pydantic import AwareDatetime

from kivora.auth import Session
from kivora.context import History, Kind, ProjectContext
from kivora.github.client import GitHubClient

router = APIRouter(tags=["changes"])


@router.get("/workspaces/{workspace_id}/projects/{project_id}/changes")
async def history(
    request: Request,
    session: Session,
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
    context = ProjectContext(
        request.app.state.sessions, gh, session.user_id, workspace_id, project_id
    )
    return await context.changes(
        since=since, until=until, kind=kind, repository_id=repository_id, limit=limit, offset=offset
    )
