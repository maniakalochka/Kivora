import hashlib
import hmac
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert

from kivora.db import DB, now
from kivora.models import ACTIVE_JOB, Catalog, Delivery, Repository, SyncJob
from kivora.secret_provider import Provider, SecretName
from kivora.sync.queue import enqueue

router = APIRouter(tags=["github"])
EVENTS = {"push", "pull_request", "issues", "release"}
MAX_BODY = 25 * 1024 * 1024


class Reference(BaseModel):
    id: int = Field(gt=0, le=2**63 - 1)


class Payload(BaseModel):
    action: str | None = None
    installation: Reference | None = None
    repository: Reference | None = None
    repositories_removed: list[Reference] = Field(default_factory=list)


async def verified_body(request: Request, provider: Provider) -> Payload:
    key = (await provider.read(SecretName.GITHUB_WEBHOOK)).get_secret_value()
    if not key:
        raise HTTPException(503, "Webhook not configured")
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > MAX_BODY:
            raise HTTPException(413, "Webhook too large")
        raw.extend(chunk)
    expected = b"sha256=" + hmac.new(key.encode(), raw, hashlib.sha256).hexdigest().encode()
    if not hmac.compare_digest(expected, request.headers.get("X-Hub-Signature-256", "").encode()):
        raise HTTPException(403, "Invalid signature")
    try:
        return Payload.model_validate_json(raw)
    except ValidationError:
        raise HTTPException(400, "Invalid webhook payload") from None


async def process(db: DB, event: str, payload: Payload) -> None:
    if payload.installation is None:
        return
    installation_id = payload.installation.id
    query = (
        select(Repository)
        .where(Repository.installation_id == installation_id, Repository.active.is_(True))
        .order_by(Repository.id)
        .with_for_update()
    )
    if event in EVENTS and payload.repository:
        for repo in await db.scalars(query.where(Repository.external_id == payload.repository.id)):
            await enqueue(db, repo.id, "webhook")
        return
    if event == "installation_repositories" and payload.action == "removed":
        query = query.where(
            Repository.external_id.in_([r.id for r in payload.repositories_removed])
        )
    elif event != "installation" or payload.action not in {"deleted", "suspend"}:
        return
    # Fail closed. Restoration requires explicit selection and a fresh user authorization.
    await db.execute(delete(Catalog).where(Catalog.installation_id == installation_id))
    for repo in await db.scalars(query):
        repo.active = False
        await db.execute(
            update(SyncJob)
            .where(SyncJob.repository_id == repo.id, ACTIVE_JOB)
            .values(
                status="failed",
                finished_at=now(),
                error="access_revoked",
                lease_id=None,
                lease_until=None,
                rerun=False,
            )
        )


@router.post("/github/webhook", status_code=202)
async def webhook(request: Request, provider: Provider, db: DB) -> dict[str, bool]:
    payload = await verified_body(request, provider)
    event = request.headers.get("X-GitHub-Event", "")
    try:
        delivery = UUID(request.headers.get("X-GitHub-Delivery", ""))
    except ValueError:
        raise HTTPException(400, "Missing or invalid delivery ID") from None
    if not event:
        raise HTTPException(400, "Missing event")
    inserted = await db.scalar(
        insert(Delivery).values(id=delivery).on_conflict_do_nothing().returning(Delivery.id)
    )
    if inserted:
        await process(db, event, payload)
    await db.commit()
    return {"duplicate": not inserted}
