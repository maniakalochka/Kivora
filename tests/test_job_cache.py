import asyncio
from uuid import uuid4

from kivora.infrastructure.redis import Unavailable
from tests.sync_helpers import claim


async def test_cached_history_requires_access_and_fresh_version(
    app, client, repository, workspace, stranger, sessions
):
    path = repository + "/syncs"
    store = app.state.store
    values = {}
    store.get.side_effect = values.get
    store.put.side_effect = lambda key, data, ttl: values.update({key: data})
    first = await client.get(path)
    key, data, ttl = store.put.call_args.args
    assert workspace.split("/")[-1] in key and ttl == 10
    assert b"password" not in data
    assert (await client.get(path)).json() == first.json()
    store.put.assert_awaited_once()
    uid = (await stranger.get("/auth/me")).json()["id"]
    await client.post(workspace + "/members", json={"user_id": uid})
    assert (await stranger.get(path)).json() == first.json()
    await client.delete(workspace + "/members/" + uid)
    assert (await stranger.get(path)).status_code == 404
    await claim(sessions)
    assert (await client.get(path)).json()[0]["status"] == "running"
    assert store.get.call_args.args[0] != key
    values.clear()
    store.get.side_effect = Unavailable
    assert (await client.get(path)).status_code == 200


async def test_idempotency_survives_completion_and_cache_loss(client, repository, sessions):
    from kivora.sync.queue import succeed

    path = repository + "/syncs"
    headers = {"Idempotency-Key": str(uuid4())}
    responses = await asyncio.gather(*(client.post(path, headers=headers) for _ in range(4)))
    assert len({r.json()["id"] for r in responses}) == 1
    task = await claim(sessions)
    assert not (await client.post(path, headers=headers)).json()["rerun"]
    await succeed(sessions, task, "acme/app", "https://github.com/acme/app", "main")
    assert (await client.post(path, headers=headers)).json()["status"] == "succeeded"
    assert len((await client.get(path)).json()) == 1
