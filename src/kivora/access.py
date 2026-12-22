from typing import Annotated
from uuid import UUID

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from kivora.auth import Session
from kivora.db import DB
from kivora.limits import limit
from kivora.models import Membership, Project


async def membership(db: AsyncSession, user_id: UUID, workspace_id: UUID) -> Membership:
    member = await db.scalar(
        select(Membership).where(
            Membership.user_id == user_id, Membership.workspace_id == workspace_id
        )
    )
    if member is None:
        raise HTTPException(404, "Workspace not found")
    return member


async def require_member(
    request: Request, db: DB, session: Session, workspace_id: UUID
) -> Membership:
    member = await membership(db, session.user_id, workspace_id)
    await limit(request, "workspace", workspace_id)
    return member


Member = Annotated[Membership, Depends(require_member)]


def require_owner(member: Member) -> Membership:
    if member.role != "owner":
        raise HTTPException(403, "Workspace owner required")
    return member


Owner = Annotated[Membership, Depends(require_owner)]


async def project_in_workspace(db: AsyncSession, workspace_id: UUID, project_id: UUID) -> Project:
    project = await db.scalar(
        select(Project).where(Project.workspace_id == workspace_id, Project.id == project_id)
    )
    if project is None:
        raise HTTPException(404, "Project not found")
    return project


async def require_project(db: DB, member: Member, project_id: UUID) -> Project:
    return await project_in_workspace(db, member.workspace_id, project_id)


ActiveProject = Annotated[Project, Depends(require_project)]
