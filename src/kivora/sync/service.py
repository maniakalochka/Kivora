from typing import Any

from pydantic import AwareDatetime, BaseModel, Field, ValidationError
from sqlalchemy.dialects.postgresql import insert

from kivora.db import Sessions
from kivora.github.client import GitHub, GitHubError, Object, parse
from kivora.github.connect import RemoteRepo
from kivora.models import Change
from kivora.sync.queue import Claim, locked_job, succeed


class Item(BaseModel):
    external_id: str = Field(min_length=1)
    url: str = Field(min_length=1)
    number: int | None = None
    title: str
    body: str | None = None
    author: str | None = None
    state: str | None = None
    occurred_at: AwareDatetime
    updated_at: AwareDatetime | None = None
    details: dict[str, Any]


def normalize(kind: str, row: Object) -> Item:
    if kind != "commit" and not isinstance(row.get("id"), int):
        raise GitHubError("incomplete_response")
    try:
        if kind == "commit":
            raw = row["commit"]
            message = raw["message"]
            committed = (raw.get("committer") or {}).get("date") or raw["author"]["date"]
            return Item(
                external_id=row["sha"],
                url=row["html_url"],
                title=message.partition("\n")[0],
                body=message,
                author=(row.get("author") or {}).get("login")
                or (raw.get("author") or {}).get("name"),
                occurred_at=committed,
                details={"parents": [p["sha"] for p in row.get("parents", [])]},
            )
        if kind == "release":
            return Item(
                external_id=str(row["id"]),
                url=row["html_url"],
                title=row.get("name") or row["tag_name"],
                body=row.get("body"),
                author=(row.get("author") or {}).get("login"),
                occurred_at=row.get("published_at") or row["created_at"],
                updated_at=row.get("updated_at"),
                state="draft" if row.get("draft") else "published",
                details={
                    k: row.get(k) for k in ("tag_name", "prerelease", "published_at", "created_at")
                },
            )
        details = {
            "closed_at": row.get("closed_at"),
            "labels": [label["name"] for label in row.get("labels", [])],
        }
        if kind == "pull":
            details.update(
                merged_at=row.get("merged_at"),
                head_sha=(row.get("head") or {}).get("sha"),
                base_sha=(row.get("base") or {}).get("sha"),
            )
        return Item(
            external_id=str(row["id"]),
            url=row["html_url"],
            number=row["number"],
            title=row["title"],
            body=row.get("body"),
            author=(row.get("user") or {}).get("login"),
            state=row["state"],
            occurred_at=row["created_at"],
            updated_at=row.get("updated_at"),
            details=details,
        )
    except KeyError, AttributeError, TypeError, ValidationError:
        raise GitHubError("incomplete_response") from None


async def save_page(sessions: Sessions, task: Claim, kind: str, rows: list[Object]) -> None:
    # GitHub's issues endpoint also lists pull requests. A moving page may repeat IDs.
    items = {}
    for row in rows:
        if kind == "issue" and "pull_request" in row:
            continue
        item = normalize(kind, row)
        items[item.external_id] = item.model_dump()
    async with sessions.begin() as db:
        await locked_job(db, task)
        if items:
            statement = insert(Change).values(
                [
                    dict(repository_id=task.repository_id, kind=kind, seen_in=task.lease_id, **item)
                    for item in items.values()
                ]
            )
            await db.execute(
                statement.on_conflict_do_update(
                    index_elements=["repository_id", "kind", "external_id"],
                    set_={
                        field: statement.excluded[field]
                        for field in [*Item.model_fields, "seen_in"]
                    },
                )
            )


async def synchronize(sessions: Sessions, gh: GitHub, task: Claim) -> None:
    token = await gh.installation_token(task.installation_id, [task.external_id])
    repo = await resolve_repository(gh, token, task.external_id)
    for kind, endpoint in (
        ("pull", "pulls"),
        ("issue", "issues"),
        ("commit", "commits"),
        ("release", "releases"),
    ):
        params = {"state": "all"} if kind in {"pull", "issue"} else {}
        try:
            async for rows in gh.pages(f"/repos/{repo.full_name}/{endpoint}", token, params=params):
                await save_page(sessions, task, kind, rows)
        except GitHubError as exc:
            if kind != "commit" or exc.code != "empty_repository":
                raise
            # Empty Git repositories return 409 for the commits endpoint.
            await save_page(sessions, task, kind, [])
    await succeed(sessions, task, repo.full_name, repo.html_url, repo.default_branch)


async def resolve_repository(gh: GitHub, token: str, external_id: int) -> RemoteRepo:
    async for page in gh.pages("/installation/repositories", token, key="repositories"):
        for row in page:
            if row.get("id") == external_id:
                return parse(RemoteRepo, row)
    raise GitHubError("access_revoked")
