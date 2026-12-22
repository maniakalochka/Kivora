from datetime import datetime
from typing import Annotated, Any
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from kivora.db import Base, now
from kivora.secret_provider import Purpose, SecretContext

PrimaryKey = Annotated[UUID, mapped_column(primary_key=True, default=uuid4)]
Created = Annotated[datetime, mapped_column(default=now)]


class User(Base):
    __tablename__ = "users"

    id: Mapped[PrimaryKey]
    email: Mapped[str] = mapped_column(unique=True)
    password_hash: Mapped[str]
    created_at: Mapped[Created]


class Login(Base):
    __tablename__ = "sessions"

    digest: Mapped[str] = mapped_column(primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    expires_at: Mapped[datetime] = mapped_column(index=True)


class Workspace(Base):
    __tablename__ = "workspaces"

    id: Mapped[PrimaryKey]
    name: Mapped[str]
    created_at: Mapped[Created]


class Membership(Base):
    __tablename__ = "memberships"
    __table_args__ = (CheckConstraint("role IN ('owner', 'member')"),)

    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), primary_key=True, index=True)
    role: Mapped[str]


class Project(Base):
    __tablename__ = "projects"
    __table_args__ = (UniqueConstraint("workspace_id", "id"),)

    id: Mapped[PrimaryKey]
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"))
    name: Mapped[str]
    created_at: Mapped[Created]


class UserCredential(Base):
    __tablename__ = "user_credentials"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "user_id"],
            ["memberships.workspace_id", "memberships.user_id"],
            ondelete="CASCADE",
        ),
        CheckConstraint("kind IN ('gitlab','bitbucket','jira','slack','llm','agent')"),
        CheckConstraint("key_version > 0"),
    )

    id: Mapped[PrimaryKey]
    workspace_id: Mapped[UUID]
    user_id: Mapped[UUID]
    kind: Mapped[str]
    ciphertext: Mapped[str]
    key_version: Mapped[int]
    created_at: Mapped[Created]

    def binding(self) -> SecretContext:
        return SecretContext(self.workspace_id, Purpose(self.kind), f"{self.user_id}:{self.id}")


class ConnectState(Base):
    __tablename__ = "github_connect_states"
    __table_args__ = (
        CheckConstraint("(ciphertext IS NULL) = (key_version IS NULL) AND key_version > 0"),
    )

    digest: Mapped[str] = mapped_column(primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"))
    session_digest: Mapped[str] = mapped_column(ForeignKey("sessions.digest", ondelete="CASCADE"))
    installation_id: Mapped[int | None] = mapped_column(BigInteger)
    ciphertext: Mapped[str | None]
    key_version: Mapped[int | None]
    expires_at: Mapped[datetime]

    def binding(self) -> SecretContext:
        return SecretContext(
            self.workspace_id, Purpose.GITHUB_PKCE, f"{self.session_digest}:{self.digest}"
        )


class Catalog(Base):
    """Short-lived result of the user's permission check, scoped to one session."""

    __tablename__ = "github_catalogs"
    __table_args__ = (CheckConstraint("key_version > 0"),)

    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"), primary_key=True)
    session_digest: Mapped[str] = mapped_column(
        ForeignKey("sessions.digest", ondelete="CASCADE"), primary_key=True
    )
    installation_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    account: Mapped[str]
    account_type: Mapped[str]
    ciphertext: Mapped[str]
    key_version: Mapped[int]
    repositories: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    expires_at: Mapped[datetime]

    def binding(self) -> SecretContext:
        return SecretContext(
            self.workspace_id, Purpose.GITHUB_OAUTH, f"{self.session_digest}:{self.installation_id}"
        )


class Installation(Base):
    __tablename__ = "github_installations"

    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"), primary_key=True)
    installation_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, index=True)
    account: Mapped[str]
    account_type: Mapped[str]
    created_at: Mapped[Created]


class Repository(Base):
    __tablename__ = "repositories"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "project_id"], ["projects.workspace_id", "projects.id"]
        ),
        ForeignKeyConstraint(
            ["workspace_id", "installation_id"],
            ["github_installations.workspace_id", "github_installations.installation_id"],
        ),
        UniqueConstraint("project_id", "external_id"),
    )
    id: Mapped[PrimaryKey]
    workspace_id: Mapped[UUID]
    project_id: Mapped[UUID]
    installation_id: Mapped[int] = mapped_column(BigInteger, index=True)
    external_id: Mapped[int] = mapped_column(BigInteger)
    full_name: Mapped[str]
    url: Mapped[str]
    default_branch: Mapped[str | None]
    active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[Created]
    last_synced_at: Mapped[datetime | None]


class Change(Base):
    __tablename__ = "changes"
    __table_args__ = (
        UniqueConstraint("repository_id", "kind", "external_id"),
        Index("ix_changes_period", "repository_id", "kind", "occurred_at"),
        CheckConstraint("kind IN ('pull','issue','commit','release')"),
    )

    id: Mapped[PrimaryKey]
    repository_id: Mapped[UUID] = mapped_column(ForeignKey("repositories.id"))
    kind: Mapped[str]
    external_id: Mapped[str]
    number: Mapped[int | None] = mapped_column(BigInteger)
    url: Mapped[str]
    title: Mapped[str]
    body: Mapped[str | None]
    author: Mapped[str | None]
    state: Mapped[str | None]
    occurred_at: Mapped[datetime]
    updated_at: Mapped[datetime | None]
    details: Mapped[dict[str, Any]] = mapped_column(JSONB)
    seen_in: Mapped[UUID]


ACTIVE_JOB = text("status IN ('queued','running','retrying')")


class SyncJob(Base):
    __tablename__ = "sync_jobs"
    __table_args__ = (
        Index("one_active_sync", "repository_id", unique=True, postgresql_where=ACTIVE_JOB),
        Index("ix_sync_history", "repository_id", "created_at"),
        Index("ix_sync_ready", "available_at", postgresql_where=ACTIVE_JOB),
        CheckConstraint("status IN ('queued','running','retrying','failed','succeeded')"),
    )
    id: Mapped[PrimaryKey]
    repository_id: Mapped[UUID] = mapped_column(ForeignKey("repositories.id"))
    trigger: Mapped[str]
    status: Mapped[str] = mapped_column(default="queued")
    attempts: Mapped[int] = mapped_column(default=0)
    error: Mapped[str | None]
    created_at: Mapped[Created]
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    available_at: Mapped[datetime] = mapped_column(default=now)
    lease_id: Mapped[UUID | None]
    lease_until: Mapped[datetime | None]
    rerun: Mapped[bool] = mapped_column(default=False)


class Delivery(Base):
    __tablename__ = "github_deliveries"
    id: Mapped[UUID] = mapped_column(primary_key=True)
    created_at: Mapped[Created]


class Outbox(Base):
    __tablename__ = "outbox"
    __table_args__ = (
        UniqueConstraint("event_type", "aggregate_id"),
        Index("ix_outbox_due", "available_at", "id", postgresql_where=text("published_at IS NULL")),
    )

    id: Mapped[PrimaryKey]
    event_type: Mapped[str]
    schema_version: Mapped[int]
    workspace_id: Mapped[UUID]
    aggregate_id: Mapped[UUID]
    payload: Mapped[dict[str, str]] = mapped_column(JSONB)
    created_at: Mapped[Created]
    available_at: Mapped[datetime]
    published_at: Mapped[datetime | None]
    attempts: Mapped[int] = mapped_column(default=0)
    last_error: Mapped[str | None]


class SyncRequest(Base):
    """The operation is implicit in the table. Manual sync has no request body."""

    __tablename__ = "sync_requests"
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    key: Mapped[UUID] = mapped_column(primary_key=True)
    request_hash: Mapped[str]
    job_id: Mapped[UUID] = mapped_column(ForeignKey("sync_jobs.id"))
