from uuid import UUID, uuid4

import httpx
import pytest
from fastapi import HTTPException

from kivora.context import ProjectContext
from tests.sync_helpers import run_once

ROOT = "/repos/acme/app"


@pytest.fixture
async def context(client, repository, app, sessions):
    ids = repository.split("/")
    uid = UUID((await client.get("/auth/me")).json()["id"])
    return ProjectContext(sessions, app.state.github, uid, UUID(ids[2]), UUID(ids[4]))


async def test_history(context, app, client, project, repository, stranger, remote, sessions):
    rid = UUID(repository.split("/")[-1])
    assert (await context.project()).repositories[0].id == rid
    assert (await context.changes()).incomplete_repositories == [rid]
    path = project + "/changes"
    assert (await stranger.get(path)).status_code == 404
    assert (await client.get(path, params={"repository_id": str(uuid4())})).status_code == 404
    remote[ROOT + "/pulls"] = [
        {
            "id": 7,
            "number": 3,
            "title": "Fix",
            "state": "closed",
            "created_at": "2026-03-10T12:00:00Z",
            "html_url": "https://github.com/acme/app/pull/3",
        }
    ]
    for endpoint in ("commits", "issues", "releases"):
        remote[ROOT + "/" + endpoint] = []
    await run_once(sessions, app.state.github)
    result = (
        await client.get(path, params={"since": "2026-03-10T12:00:00Z", "kind": "pull"})
    ).json()
    assert result["incomplete_repositories"] == []
    assert result["items"][0]["url"].endswith("/pull/3")
    assert not (await client.get(path, params={"until": "2026-03-10T12:00:00Z"})).json()["items"]
    assert (await client.get(path, params={"since": "2026-03-10"})).status_code == 422
    assert not (await context.changes(kind="release")).items


async def test_context_rechecks_access(context, stranger, client, workspace, repository, remote):
    uid = (await stranger.get("/auth/me")).json()["id"]
    await client.post(workspace + "/members", json={"user_id": uid})
    reader = ProjectContext(
        context.sessions, context.github, UUID(uid), context.workspace_id, context.project_id
    )
    assert (await reader.project()).repositories
    await client.delete(workspace + "/members/" + uid)
    rid = UUID(repository.split("/")[-1])
    remote.clear()
    for method, params in (
        (reader.project, ()),
        (reader.changes, ()),
        (reader.file, (rid, "test.py")),
        (reader.diff, (rid, 1)),
        (reader.related_issues, (rid, 1)),
    ):
        with pytest.raises(HTTPException) as exc:
            await method(*params)
        assert exc.value.status_code == 404


async def test_authorized_files(context, repository, remote, client, stranger):
    rid = UUID(repository.split("/")[-1])
    tree = "b" * 40
    blob = "c" * 40
    remote[ROOT + "/commits"] = [{"sha": "a" * 40, "commit": {"tree": {"sha": tree}}}]
    entry = {"path": "hello.py", "mode": "100644", "type": "blob", "size": 2, "sha": blob}
    remote[ROOT + "/git/trees/" + tree] = {"tree": [entry]}
    remote[ROOT + "/git/blobs/" + blob] = {"encoding": "base64", "content": "aGk=", "size": 2}
    assert (await client.get(repository + "/file?path=hello.py")).json()["data"] == "hi"
    assert (await stranger.get(repository + "/file?path=hello.py")).status_code == 404
    source = await context.file(rid, "hello.py")
    assert source.status == "ok" and source.data == "hi" and "a" * 40 in source.url
    for path in ("../hello.py", ".env", ".git/config", "dir/private.pem", "/etc/passwd"):
        assert (await context.file(rid, path)).reason == "path_denied"
    entry["mode"] = "120000"
    assert (await context.file(rid, "hello.py")).reason == "path_denied"
    entry.update(mode="100644", size=2**21)
    assert (await context.file(rid, "hello.py")).reason == "too_large"
    remote[ROOT + "/commits"] = httpx.Response(404)
    assert (await context.file(rid, "hello.py")).status == "unavailable"


async def test_diff_and_source_links(context, repository, remote, client):
    rid = UUID(repository.split("/")[-1])
    path = ROOT + "/pulls/3"
    remote[path] = {
        "html_url": "https://github.com/acme/app/pull/3",
        "base": {"sha": "a"},
        "head": {"sha": "b"},
        "changed_files": 1,
    }
    patch = {
        "filename": "a.py",
        "status": "added",
        "patch": "@@ -0,0 +1 @@\n+test",
        "additions": 1,
        "deletions": 0,
    }
    remote[path + "/files"] = [patch]
    assert (await context.diff(rid, 3)).status == "ok"
    assert (await client.get(repository + "/pulls/3/diff")).json()["data"][0]["patch"] == patch[
        "patch"
    ]
    patch.pop("patch")
    assert (await context.diff(rid, 3)).reason == "missing_or_incomplete_patch"
    remote[path]["changed_files"] = 4
    assert (await context.diff(rid, 3)).reason == "file_count_mismatch"
    node = {
        "title": "Fix",
        "url": "https://github.com/acme/app/issues/1",
        "number": 1,
        "state": "OPEN",
        "repository": {"databaseId": 101},
    }
    connection = {
        "pageInfo": {"hasNextPage": False},
        "nodes": [node, {**node, "repository": {"databaseId": 404}}],
    }
    remote["/graphql"] = {
        "data": {"repository": {"pullRequest": {"closingIssuesReferences": connection}}}
    }
    links = await context.related_issues(rid, 3)
    assert links.status == "partial" and len(links.data) == 1 and links.data[0].url == node["url"]
