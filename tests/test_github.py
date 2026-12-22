import time
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from sqlalchemy import select

from kivora.github.client import GitHub, GitHubError, check_status
from kivora.models import SyncJob


def state(url):
    return parse_qs(urlsplit(url).query)["state"][0]


async def test_installation_proof(client, stranger, workspace, project, remote, sessions):
    path = workspace + "/github/connect"
    assert (await stranger.post(path)).status_code == 404
    install = (await client.post(path)).json()["url"]
    setup = f"/github/setup?installation_id=888&state={state(install)}"
    assert (await stranger.get(setup)).status_code == 400
    oauth = (await client.get(setup)).headers["location"]
    assert "code_challenge_method=S256" in oauth
    assert (await client.get(setup)).status_code == 400
    callback = f"/github/callback?state={state(oauth)}&code=ok"
    assert (await client.get(callback)).status_code == 403
    assert (await client.get(callback)).status_code == 400
    assert not (await client.get(workspace + "/github/available")).json()
    install = (await client.post(path)).json()["url"]
    oauth = (await client.get(f"/github/setup?installation_id=77&state={state(install)}")).headers[
        "location"
    ]
    callback = f"/github/callback?state={state(oauth)}&code=ok"
    assert (await stranger.get(callback)).status_code == 400
    response = await client.get(callback)
    assert response.status_code == 200
    assert response.json()[0]["account_type"] == "Organization"
    assert (await client.get(callback)).status_code == 400
    assert (await stranger.get(workspace + "/github/available")).status_code == 404
    selection = {"installation_id": 77, "repository_ids": [99]}
    assert (await client.post(project + "/repositories", json=selection)).status_code == 403
    selection["repository_ids"] = [101]
    other = (await client.post("/workspaces", json={"name": "Other"})).json()["id"]
    other_path = f"/workspaces/{other}/projects"
    pid = (await client.post(other_path, json={"name": "New"})).json()["id"]
    assert (
        await client.post(other_path + f"/{pid}/repositories", json=selection)
    ).status_code == 403
    for _ in range(2):
        result = await client.post(project + "/repositories", json=selection)
        assert result.json()[0]["external_id"] == 101
    assert len((await client.get(project + "/repositories")).json()) == 1
    async with sessions() as db:
        assert len((await db.scalars(select(SyncJob))).all()) == 1


async def test_pagination_and_origin(settings, provider):
    def handler(request):
        assert request.url.host == "api.github.com"
        if request.url.params.get("page") == "2":
            return httpx.Response(200, json=[{"id": 2}])
        return httpx.Response(200, json=[{"id": 1}], headers={"link": f'<{next_url}>; rel="next"'})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        gh = GitHub(settings, http, provider)
        next_url = "https://api.github.com/repositories/123/issues?page=2"
        assert [page async for page in gh.pages("/repos/acme/app/issues", "token")] == [
            [{"id": 1}],
            [{"id": 2}],
        ]
        for bad_url in ("https://example.com/", "/repos/acme/app/issues"):
            next_url = bad_url
            with pytest.raises(GitHubError, match="invalid_pagination_url"):
                _ = [page async for page in gh.pages("/repos/acme/app/issues", "token")]


@pytest.mark.parametrize(
    ("status", "headers", "retry", "minimum"),
    [
        (429, {"retry-after": "77"}, True, 77),
        (
            403,
            {"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(int(time.time()) + 600)},
            True,
            500,
        ),
        (403, {}, False, 0),
        (502, {}, True, 0),
        (404, {}, False, 0),
        (206, {}, False, 0),
    ],
)
def test_errors(status, headers, retry, minimum):
    with pytest.raises(GitHubError) as error:
        check_status(httpx.Response(status, headers=headers, text="sensitive data"))
    assert error.value.retry is retry
    assert error.value.delay >= minimum
    assert "sensitive" not in str(error.value)


async def test_personal_installation_expiry_and_app_id(
    client, remote, workspace, project, sessions
):
    from datetime import timedelta

    from sqlalchemy import update

    from kivora.db import now
    from kivora.models import Catalog, ConnectState

    async def begin():
        url = (await client.post(workspace + "/github/connect?installation_id=77")).json()["url"]
        return f"/github/callback?state={state(url)}&code=ok"

    account = remote["/user/installations"]["installations"][0]
    account["account"]["type"] = "User"
    account["app_id"] = 123
    assert (await client.get(await begin())).status_code == 403
    account["app_id"] = 42
    expired = await begin()
    async with sessions.begin() as db:
        await db.execute(update(ConnectState).values(expires_at=now() - timedelta(seconds=10)))
    assert (await client.get(expired)).status_code == 400
    response = await client.get(await begin())
    assert response.json()[0]["account_type"] == "User"
    selection = {"installation_id": 77, "repository_ids": [101]}
    remote["/installation/repositories"] = {"repositories": []}
    assert (await client.post(project + "/repositories", json=selection)).status_code == 403
    async with sessions.begin() as db:
        await db.execute(update(Catalog).values(expires_at=now() - timedelta(seconds=10)))
    assert (await client.get(workspace + "/github/available")).json() == []
    assert (await client.post(project + "/repositories", json=selection)).status_code == 403
    assert not (await client.get(project + "/repositories")).json()


async def test_invalid_page_and_network_timeout(settings, provider):
    def handler(request):
        if request.url.path == "/timeout":
            raise httpx.ReadTimeout("test")
        return httpx.Response(200, json={"repositories": [], "total_count": 3})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        gh = GitHub(settings, http, provider)
        with pytest.raises(GitHubError, match="incomplete_response"):
            _ = [
                page
                async for page in gh.pages(
                    "/installation/repositories", "token", key="repositories"
                )
            ]
        with pytest.raises(GitHubError, match="network_error") as raised:
            await gh.obj("/timeout")
        assert raised.value.retry


async def test_browser_return(settings, client, stranger, workspace, remote):
    settings.frontend_url = "http://localhost:5173/"
    headers = {"Accept": "text/html,application/xhtml+xml"}
    target = "http://localhost:5173/github/return?status="
    install = (await client.post(workspace + "/github/connect")).json()["url"]
    setup = f"/github/setup?installation_id=77&state={state(install)}"
    oauth = (await client.get(setup, headers=headers)).headers["location"]
    assert oauth.startswith("https://github.com/login/oauth/authorize?")
    callback = f"/github/callback?state={state(oauth)}&code=ok"
    assert (await stranger.get(callback, headers=headers)).headers["location"] == target + "400"
    response = await client.get(callback, headers=headers)
    assert response.status_code == 303
    assert response.headers["location"] == target + "200"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert (await client.get(workspace + "/github/available")).json()[0]["installation_id"] == 77
    assert (await client.get(callback)).status_code == 400
    assert (await client.get(setup, headers=headers)).headers["location"] == target + "400"


async def test_revoked_user_authorization_and_corrupt_catalog(
    client, workspace, project, remote, sessions
):
    from sqlalchemy import update

    from kivora.models import Catalog

    url = (await client.post(workspace + "/github/connect?existing=true")).json()["url"]
    assert (await client.get("/github/callback?code=ok&state=" + state(url))).status_code == 200
    remote["/user/installations/77/repositories"] = {"repositories": []}
    selection = {"installation_id": 77, "repository_ids": [101]}
    assert (await client.post(project + "/repositories", json=selection)).status_code == 403
    async with sessions.begin() as db:
        await db.execute(update(Catalog).values(ciphertext="corrupt-marker"))
    result = await client.post(project + "/repositories", json=selection)
    assert result.status_code == 503
    assert result.json() == {"detail": "secret_unavailable"}
    async with sessions() as db:
        assert await db.scalar(select(SyncJob)) is None
