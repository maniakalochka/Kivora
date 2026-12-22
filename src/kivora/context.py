"""The internal, user-scoped read interface. No model or agent dependencies."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from kivora.access import membership, project_in_workspace
from kivora.db import Sessions
from kivora.github.client import GitHub, GitHubError
from kivora.github.connect import RemoteRepo
from kivora.github.content import Patch, RelatedIssue, Source, closing_issues, file_text, pull_diff
from kivora.models import Change, Project, Repository, SyncJob
from kivora.repositories import RepositoryView, find_repository
from kivora.sync.service import Item, resolve_repository
from kivora.workspaces import ProjectView

Kind = Literal["pull", "issue", "commit", "release"]


class ProjectInfo(BaseModel):
    project: ProjectView
    repositories: list[RepositoryView]


class Record(Item):
    kind: Kind
    repository_id: UUID


class History(BaseModel):
    items: list[Record]
    has_more: bool
    incomplete_repositories: list[UUID]


@dataclass(frozen=True)
class ProjectContext:
    sessions: Sessions
    github: GitHub
    user_id: UUID
    workspace_id: UUID
    project_id: UUID

    async def _project(self, db: AsyncSession) -> Project:
        await membership(db, self.user_id, self.workspace_id)
        return await project_in_workspace(db, self.workspace_id, self.project_id)

    async def project(self) -> ProjectInfo:
        async with self.sessions() as db:
            project = await self._project(db)
            repos = await db.scalars(
                select(Repository)
                .where(Repository.project_id == project.id, Repository.active.is_(True))
                .order_by(Repository.full_name)
            )
            return ProjectInfo(
                project=ProjectView.model_validate(project, from_attributes=True),
                repositories=[
                    RepositoryView.model_validate(r, from_attributes=True) for r in repos
                ],
            )

    async def changes(
        self,
        *,
        since: datetime | None = None,
        until: datetime | None = None,
        kind: Kind | None = None,
        repository_id: UUID | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> History:
        if (
            any(t is not None and t.utcoffset() is None for t in (since, until))
            or (since and until and since >= until)
            or not 1 <= limit <= 100
            or offset < 0
        ):
            raise HTTPException(422, "Expected aware timestamps, since < until and a valid page")
        async with self.sessions() as db:
            project = await self._project(db)
            filters = [Repository.project_id == project.id, Repository.active.is_(True)]
            if repository_id:
                await find_repository(db, project, repository_id)
                filters.append(Repository.id == repository_id)
            last_status = (
                select(SyncJob.status)
                .where(SyncJob.repository_id == Repository.id)
                .order_by(SyncJob.created_at.desc(), SyncJob.id)
                .limit(1)
                .scalar_subquery()
            )
            incomplete = await db.scalars(
                select(Repository.id).where(*filters, last_status.is_distinct_from("succeeded"))
            )
            query = select(Change).join(Repository).where(*filters)
            if since:
                query = query.where(Change.occurred_at >= since)
            if until:
                query = query.where(Change.occurred_at < until)
            if kind:
                query = query.where(Change.kind == kind)
            rows = (
                await db.scalars(
                    query.order_by(Change.occurred_at.desc(), Change.id)
                    .offset(offset)
                    .limit(limit + 1)
                )
            ).all()
            return History(
                items=[Record.model_validate(r, from_attributes=True) for r in rows[:limit]],
                has_more=len(rows) > limit,
                incomplete_repositories=list(incomplete),
            )

    async def _read[T](
        self, repository_id: UUID, fetch: Callable[[str, RemoteRepo], Awaitable[Source[T]]]
    ) -> Source[T]:
        async with self.sessions() as db:
            project = await self._project(db)
            repo = await find_repository(db, project, repository_id)
        try:
            token = await self.github.installation_token(repo.installation_id, [repo.external_id])
            remote = await resolve_repository(self.github, token, repo.external_id)
            result = await fetch(token, remote)
            # A large diff can take several requests. Recheck access before releasing it.
            async with self.sessions() as db:
                current = await self._project(db)
                await find_repository(db, current, repository_id)
            return result
        except GitHubError as exc:
            if exc.code == "rate_limited":
                raise
            return Source(status="unavailable", url=repo.url, reason=exc.code)
        except KeyError, TypeError, AttributeError, IndexError:
            return Source(status="unavailable", url=repo.url, reason="incomplete_response")

    async def file(self, repository_id: UUID, path: str, ref: str | None = None) -> Source[str]:
        return await self._read(
            repository_id, lambda token, repo: file_text(self.github, token, repo, path, ref)
        )

    async def diff(self, repository_id: UUID, number: int) -> Source[list[Patch]]:
        return await self._read(
            repository_id, lambda token, repo: pull_diff(self.github, token, repo, number)
        )

    async def related_issues(self, repository_id: UUID, number: int) -> Source[list[RelatedIssue]]:
        return await self._read(
            repository_id, lambda token, repo: closing_issues(self.github, token, repo, number)
        )
