from datetime import timedelta

from sqlalchemy import select, update

from kivora.auth import COOKIE
from kivora.db import now
from kivora.models import Login, User


async def test_auth(client, sessions):
    assert (await client.get("/health")).json() == {"status": "ok"}
    assert (await client.get("/openapi.json")).status_code == 200
    assert (await client.get("/auth/me")).status_code == 401
    data = {"email": "User@example.com", "password": "hard-to-guess-1234"}
    response = await client.post("/auth/register", json=data)
    assert response.status_code == 201
    assert "httponly" in response.headers["set-cookie"].lower()
    assert response.json()["email"] == "user@example.com"
    assert (await client.get("/auth/me")).json() == response.json()
    assert (await client.post("/auth/register", json=data)).status_code == 409
    cookie = client.cookies[COOKIE]
    async with sessions() as db:
        assert (await db.scalar(select(User.password_hash))).startswith("$argon2id$")
        assert (await db.scalar(select(Login.digest))) != cookie
    assert (await client.post("/auth/logout")).status_code == 204
    client.cookies.set(COOKIE, cookie)
    assert (await client.get("/auth/me")).status_code == 401
    client.cookies.clear()
    assert (
        await client.post("/auth/login", json={**data, "password": "not-a-valid-password"})
    ).status_code == 401
    assert (await client.post("/auth/login", json=data)).json() == response.json()
    async with sessions.begin() as db:
        await db.execute(update(Login).values(expires_at=now() - timedelta(seconds=1)))
    assert (await client.get("/auth/me")).status_code == 401
    assert (
        "xyz123" not in (await client.post("/auth/login", json={**data, "password": "xyz123"})).text
    )
    client.headers.clear()
    assert (await client.post("/auth/register", json=data)).status_code == 403


async def test_tenants_and_revocation(client, workspace, project, stranger):
    assert (await stranger.get("/workspaces")).json() == []
    assert (await stranger.get(workspace)).status_code == 404
    assert (await stranger.get(project)).status_code == 404
    other = (await stranger.post("/workspaces", json={"name": "Mine"})).json()["id"]
    assert (
        await stranger.get(f"/workspaces/{other}/projects/" + project.split("/")[-1])
    ).status_code == 404
    uid = (await stranger.get("/auth/me")).json()["id"]
    assert (await client.post(workspace + "/members", json={"user_id": uid})).json()[
        "role"
    ] == "member"
    assert (await stranger.get(project)).json()["name"] == "Backend"
    assert (await stranger.post(workspace + "/projects", json={"name": "No"})).status_code == 403
    assert (await stranger.delete(workspace + "/members/" + uid)).status_code == 403
    assert (await client.delete(workspace + "/members/" + uid)).status_code == 204
    assert (await stranger.get(project)).status_code == 404
