import json
import os
from pathlib import Path
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
import jwt
import pytest
from alembic import command
from alembic.config import Config
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from pydantic import SecretStr
from sqlalchemy import URL, make_url, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from kivora.api import create_app
from kivora.config import Settings
from kivora.github.client import READ, GitHub
from kivora.secret_provider import Ciphertext, InvalidSecret, SecretName


@pytest.fixture(scope="session")
def test_db_url():
    return os.getenv("TEST_DATABASE_URL") or URL.create(
        "postgresql+asyncpg",
        username="kivora",
        password=Path("secrets/test-password").read_text().strip(),
        host="127.0.0.1",
        port=55432,
        database="kivora_test",
    )


@pytest.fixture
async def sessions(test_db_url):
    url = test_db_url
    assert make_url(url).drivername == "postgresql+asyncpg" and (
        make_url(url).database or ""
    ).endswith("_test")
    schema = f"test_{uuid4().hex}"
    engine = create_async_engine(url, connect_args={"server_settings": {"search_path": schema}})

    def upgrade(connection):
        cfg = Config("alembic.ini")
        cfg.attributes["connection"] = connection
        command.upgrade(cfg, "head")

    try:
        async with engine.begin() as conn:
            await conn.execute(text(f"CREATE SCHEMA {schema}"))
            await conn.run_sync(upgrade)
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        async with engine.begin() as conn:
            await conn.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
        await engine.dispose()


@pytest.fixture
def settings():
    return Settings(
        _env_file=None,
        public_url="http://test",
        github_app_slug="kivora-test",
        github_app_id=42,
        github_client_id="client",
    )


@pytest.fixture
def provider(key):
    pem = key[0].read_text()

    class TestProvider:
        def __init__(self):
            self.values = {}

        async def encrypt(self, context, value):
            ciphertext = Ciphertext("test:v1:" + uuid4().hex, 1)
            self.values[context, ciphertext.value] = value
            return ciphertext

        async def decrypt(self, context, value):
            try:
                return self.values[context, value]
            except KeyError:
                raise InvalidSecret() from None

        async def read(self, name):
            return SecretStr(
                {
                    SecretName.GITHUB_OAUTH: "oauth-test",
                    SecretName.GITHUB_WEBHOOK: "webhook-test",
                    SecretName.GITHUB_KEY: pem,
                    SecretName.RATE_KEY: "test-rate-key",
                    SecretName.API_DB: "test",
                }[name]
            )

    return TestProvider()


@pytest.fixture
async def app(settings, sessions, provider):
    store = AsyncMock()
    store.evaluate.return_value = 0
    store.get.return_value = None
    app = create_app(settings, sessions, provider, store)
    async with app.router.lifespan_context(app):
        yield app


def browser(app):
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test", headers={"X-Kivora": "1"}
    )


@pytest.fixture
async def client(app):
    async with browser(app) as client:
        yield client


@pytest.fixture
async def stranger(app):
    async with browser(app) as other:
        await register(other, "other@example.com")
        yield other


async def register(client, email="dev@example.com"):
    response = await client.post(
        "/auth/register", json={"email": email, "password": "password-1234567"}
    )
    assert response.status_code == 201
    return response.json()


@pytest.fixture
async def workspace(client):
    await register(client)
    ws = (await client.post("/workspaces", json={"name": "Test"})).json()
    return f"/workspaces/{ws['id']}"


@pytest.fixture
async def project(client, workspace):
    project = (await client.post(workspace + "/projects", json={"name": "Backend"})).json()
    return f"{workspace}/projects/{project['id']}"


@pytest.fixture(scope="session")
def key(tmp_path_factory):
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    path = tmp_path_factory.mktemp("keys") / "test.pem"
    path.write_bytes(
        private.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return path, private.public_key()


@pytest.fixture
async def remote(app, settings, key):
    _, public = key
    data = {
        "/user/installations": {
            "installations": [
                {"id": 77, "app_id": 42, "account": {"login": "acme", "type": "Organization"}}
            ]
        },
        "/user/installations/77/repositories": {
            "repositories": [
                {
                    "id": 101,
                    "full_name": "acme/app",
                    "html_url": "https://github.com/acme/app",
                    "default_branch": "main",
                }
            ]
        },
    }
    data["/installation/repositories"] = data["/user/installations/77/repositories"]

    def handler(request):
        path = request.url.path
        if path == "/login/oauth/access_token":
            payload = json.loads(request.content)
            assert payload["code"] == "ok" and len(payload["code_verifier"]) >= 43
            return httpx.Response(200, json={"access_token": "user"})
        token = request.headers["Authorization"].split()[1]
        if path == "/app/installations/77/access_tokens":
            assert jwt.decode(token, public, algorithms=["RS256"])["iss"] == "client"
            assert json.loads(request.content) == {"permissions": READ, "repository_ids": [101]}
            return httpx.Response(201, json={"token": "installation"})
        assert token == ("user" if path.startswith("/user/") else "installation")
        value = data[path]
        return value if isinstance(value, httpx.Response) else httpx.Response(200, json=value)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        app.state.github = GitHub(settings, http, app.state.provider)
        yield data


@pytest.fixture
async def repository(client, workspace, project, remote):
    url = (await client.post(workspace + "/github/connect?existing=true")).json()["url"]
    state = parse_qs(urlsplit(url).query)["state"][0]
    assert (await client.get("/github/callback?code=ok&state=" + state)).status_code == 200
    result = await client.post(
        project + "/repositories", json={"installation_id": 77, "repository_ids": [101]}
    )
    assert result.status_code == 200
    return project + "/repositories/" + result.json()[0]["id"]
