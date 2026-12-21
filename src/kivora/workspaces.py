from collections.abc import Sequence
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, StringConstraints
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from kivora.access import ActiveProject, Member, Owner
from kivora.auth import Session, protect_write
from kivora.db import DB
from kivora.models import Membership, Project, User, Workspace

router = APIRouter(prefix="/workspaces", tags=["workspaces"], dependencies=[Depends(protect_write)])


class Name(BaseModel):
    name: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=150, pattern=r"^[^\x00]+$"
        ),
    ]


class WorkspaceView(Name):
    id: UUID
    created_at: datetime


class ProjectView(WorkspaceView):
    workspace_id: UUID


class MemberInput(BaseModel):
    user_id: UUID


class MemberView(MemberInput):
    role: Literal["owner", "member"]


@router.post("", status_code=201, response_model=WorkspaceView)
async def create_workspace(body: Name, db: DB, session: Session) -> Workspace:
    workspace = Workspace(name=body.name)
    db.add(workspace)
    await db.flush()
    db.add(Membership(workspace_id=workspace.id, user_id=session.user_id, role="owner"))
    await db.commit()
    return workspace


@router.get("", response_model=list[WorkspaceView])
async def list_workspaces(db: DB, session: Session) -> Sequence[Workspace]:
    return (
        await db.scalars(
            select(Workspace)
            .join(Membership)
            .where(Membership.user_id == session.user_id)
            .order_by(Workspace.created_at)
        )
    ).all()


@router.get("/{workspace_id}", response_model=WorkspaceView)
async def get_workspace(db: DB, member: Member) -> Workspace:
    return (await db.scalars(select(Workspace).where(Workspace.id == member.workspace_id))).one()


@router.post("/{workspace_id}/members", status_code=201, response_model=MemberView)
async def add_member(body: MemberInput, db: DB, owner: Owner) -> Membership:
    if not await db.get(User, body.user_id):
        raise HTTPException(404, "User not found")
    member = await db.scalar(
        insert(Membership)
        .values(workspace_id=owner.workspace_id, user_id=body.user_id, role="member")
        .on_conflict_do_nothing()
        .returning(Membership)
    )
    if member is None:
        raise HTTPException(409, "Already a member")
    await db.commit()
    return member


@router.get("/{workspace_id}/members", response_model=list[MemberView])
async def members(db: DB, member: Member) -> Sequence[Membership]:
    return (
        await db.scalars(select(Membership).where(Membership.workspace_id == member.workspace_id))
    ).all()


@router.delete("/{workspace_id}/members/{user_id}", status_code=204)
async def remove_member(db: DB, owner: Owner, user_id: UUID) -> None:
    member = await db.get(Membership, (owner.workspace_id, user_id))
    if member is None or member.role != "member":
        raise HTTPException(404, "Member not found")
    await db.delete(member)
    await db.commit()


@router.post("/{workspace_id}/projects", status_code=201, response_model=ProjectView)
async def create_project(body: Name, db: DB, owner: Owner) -> Project:
    project = Project(workspace_id=owner.workspace_id, name=body.name)
    db.add(project)
    await db.commit()
    return project


@router.get("/{workspace_id}/projects", response_model=list[ProjectView])
async def list_projects(db: DB, member: Member) -> Sequence[Project]:
    return (
        await db.scalars(
            select(Project)
            .where(Project.workspace_id == member.workspace_id)
            .order_by(Project.created_at)
        )
    ).all()


@router.get("/{workspace_id}/projects/{project_id}", response_model=ProjectView)
async def get_project(project: ActiveProject) -> Project:
    return project
