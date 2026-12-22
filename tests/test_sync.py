import asyncio
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import select, update

from kivora.db import now
from kivora.github.client import GitHubError
from kivora.models import Change, SyncJob
from kivora.sync.queue import MAX_ATTEMPTS, LostLease, fail
from kivora.sync.service import save_page
from tests.sync_helpers import claim, run_once

ROOT = "/repos/acme/app"
DATE = "2026-01-03T00:00:00Z"


@pytest.fixture
def history(remote):
    common = {
        "id": 123,
        "number": 1,
        "html_url": "https://github.com/acme/app/pull/1",
        "title": "First",
        "state": "open",
        "created_at": DATE,
    }
    remote.update(
        {
            ROOT + "/pulls": [common, common],
            ROOT + "/issues": [{**common, "pull_request": {}}, {**common, "id": 124, "number": 2}],
            ROOT + "/commits": [
                {
                    "sha": "abc",
                    "html_url": "https://github.com/acme/app/commit/abc",
                    "commit": {"message": "Test", "committer": {"date": DATE}},
                }
            ],
            ROOT + "/releases": [
                {
                    "id": 999,
                    "tag_name": "v1",
                    "created_at": DATE,
                    "html_url": "https://github.com/acme/app/releases/tag/v1",
                }
            ],
        }
    )
    return remote


async def test_initial_manual_resync(app, sessions, repository, client, history, stranger):
    path = repository + "/syncs"
    initial = (await client.get(path)).json()[0]
    assert initial["status"] == "queued" and initial["trigger"] == "initial"
    assert (await stranger.get(path)).status_code == 404
    assert (await stranger.post(path)).status_code == 404
    assert await run_once(sessions, app.state.github)
    result = (await client.get(path + "/" + initial["id"])).json()
    assert result["status"] == "succeeded" and result["finished_at"]
    history[ROOT + "/pulls"][0]["title"] = "Second"
    assert (await client.post(path)).status_code == 202
    assert await run_once(sessions, app.state.github)
    assert not await run_once(sessions, app.state.github)
    assert len((await client.get(path)).json()) == 2
    async with sessions() as db:
        records = (await db.scalars(select(Change))).all()
        assert len(records) == 4
        assert {item.kind for item in records} == {"issue", "pull", "commit", "release"}
        assert next(row for row in records if row.kind == "pull").title == "Second"


async def test_claim_concurrency_and_crash(sessions, repository, client):
    results = await asyncio.gather(claim(sessions), claim(sessions))
    assert results.count(None) == 1
    original = next(task for task in results if task)
    async with sessions.begin() as db:
        await db.execute(update(SyncJob).values(lease_until=now() - timedelta(seconds=1)))
    current = await claim(sessions)
    assert current.job_id == original.job_id and current.lease_id != original.lease_id
    with pytest.raises(LostLease):
        await save_page(sessions, original, "commit", [])
    with pytest.raises(LostLease):
        await fail(sessions, original, GitHubError("old"))
    async with sessions.begin() as db:
        await db.execute(
            update(SyncJob).values(attempts=MAX_ATTEMPTS, lease_until=now() - timedelta(seconds=1))
        )
    assert not await claim(sessions)
    final = (await client.get(repository + "/syncs")).json()[0]
    assert final["status"] == "failed" and final["error"] == "lease_expired"


async def test_retry_limit_and_coalescing(app, sessions, client, repository, history):
    path = repository + "/syncs"
    history[ROOT + "/issues"] = httpx.Response(429, headers={"retry-after": "123"})
    for attempt in range(1, MAX_ATTEMPTS + 1):
        assert await run_once(sessions, app.state.github)
        current = (await client.get(path)).json()[0]
        assert current["attempts"] == attempt and current["error"] == "rate_limited"
        assert not await claim(sessions)
        if attempt < MAX_ATTEMPTS:
            assert current["status"] == "retrying"
            async with sessions.begin() as db:
                job = await db.scalar(select(SyncJob))
                assert job.available_at > now() + timedelta(seconds=119)
                job.available_at = now() - timedelta(seconds=1)
    assert current["status"] == "failed"
    async with sessions() as db:
        assert len((await db.scalars(select(Change))).all()) == 1
    history[ROOT + "/issues"] = []
    await client.post(path)
    task = await claim(sessions)
    for _ in range(3):
        assert (await client.post(path)).json()["rerun"]
    from kivora.sync.service import synchronize

    await synchronize(sessions, app.state.github, task)
    assert [job["status"] for job in (await client.get(path)).json()] == [
        "queued",
        "succeeded",
        "failed",
    ]


async def test_incomplete_sync_preserves_previous_data(
    app, client, repository, project, history, sessions
):
    await run_once(sessions, app.state.github)
    history[ROOT + "/pulls"] = []
    history[ROOT + "/commits"] = httpx.Response(409, json={"message": "Conflict"})
    await client.post(repository + "/syncs")
    await run_once(sessions, app.state.github)
    assert (await client.get(repository + "/syncs")).json()[0]["status"] == "failed"
    result = (await client.get(project + "/changes")).json()
    assert result["incomplete_repositories"] == [repository.split("/")[-1]]
    assert len(result["items"]) == 4
    history[ROOT + "/commits"] = httpx.Response(409, json={"message": "Git Repository is empty."})
    await client.post(repository + "/syncs")
    await run_once(sessions, app.state.github)
    result = (await client.get(project + "/changes")).json()
    assert not result["incomplete_repositories"]
    assert {item["kind"] for item in result["items"]} == {"issue", "release"}


async def test_replayed_event_is_scoped_and_cannot_repeat_effects(
    app, sessions, repository, history
):
    from uuid import uuid4

    from kivora.events import Outcome
    from kivora.worker import handle
    from tests.sync_helpers import latest

    event = await latest(sessions)
    for name in ("event_id", "workspace_id", "repository_id", "job_id", "project_id"):
        assert (
            await handle(sessions, app.state.github, event.model_copy(update={name: uuid4()}))
            == Outcome.DEAD
        )
    assert await handle(sessions, app.state.github, event) == Outcome.SUCCEEDED
    assert await handle(sessions, app.state.github, event) == Outcome.DUPLICATE
    async with sessions() as db:
        assert (await db.scalar(select(SyncJob))).attempts == 1
        assert len((await db.scalars(select(Change))).all()) == 4
