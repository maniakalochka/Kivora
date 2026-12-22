import asyncio
import logging
import traceback
from unittest.mock import AsyncMock

import httpx
import pytest
from pydantic import ValidationError

from kivora.config import Settings
from kivora.infrastructure.openbao import OpenBao
from kivora.secret_provider import InvalidSecret, SecretDenied, SecretName, SecretUnavailable

MARKER = "sensitive-marker"


@pytest.fixture
def identity(tmp_path):
    for name in ("role-id", "secret-id"):
        path = tmp_path / name
        path.write_text(MARKER)
        path.chmod(0o400)
    return tmp_path


def auth():
    return httpx.Response(
        200, json={"auth": {"client_token": MARKER, "lease_duration": 60, "renewable": True}}
    )


async def test_single_login_renewal_expiry_and_close(identity, caplog):
    paths = []

    async def handler(request):
        paths.append(request.url.path)
        if request.url.path.endswith("/login"):
            assert "authorization" not in request.headers
            await asyncio.sleep(0)
            return auth()
        assert request.headers["authorization"] == "Bearer " + MARKER
        if request.url.path.endswith("/renew-self"):
            return auth()
        if request.url.path.endswith("/revoke-self"):
            return httpx.Response(204)
        return httpx.Response(200, json={"data": {"data": {"value": MARKER}}})

    caplog.set_level(logging.DEBUG)
    async with httpx.AsyncClient(
        base_url="https://openbao/v1/", transport=httpx.MockTransport(handler)
    ) as http:
        provider = OpenBao(http, identity, 0)
        values = await asyncio.gather(*(provider.read(SecretName.API_DB) for _ in range(5)))
        assert all(s.get_secret_value() == MARKER for s in values)
        assert MARKER not in repr(values)
        provider._renew_at = 0
        await provider.read(SecretName.API_DB)
        provider._expires_at = provider._renew_at = 0
        await provider.read(SecretName.API_DB)
        await provider.close()
    assert paths.count("/v1/auth/approle/login") == 2
    assert paths.count("/v1/auth/token/renew-self") == 1
    assert paths[-1] == "/v1/auth/token/revoke-self"
    assert MARKER not in caplog.text


@pytest.mark.parametrize(
    "status, expected, attempts",
    [
        (None, SecretUnavailable, 3),
        (503, SecretUnavailable, 3),
        (403, SecretDenied, 1),
        (400, InvalidSecret, 1),
        (200, InvalidSecret, 1),
        (307, InvalidSecret, 1),
    ],
)
async def test_fail_closed_and_redacted(identity, monkeypatch, caplog, status, expected, attempts):
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        if status is None:
            raise httpx.ConnectError(MARKER, request=request)
        return httpx.Response(status, text=MARKER)

    sleep = AsyncMock()
    monkeypatch.setattr(asyncio, "sleep", sleep)
    caplog.set_level(logging.DEBUG)
    async with httpx.AsyncClient(
        base_url="https://openbao/v1/", transport=httpx.MockTransport(handler)
    ) as http:
        with pytest.raises(expected) as error:
            await OpenBao(http, identity, 2).read(SecretName.API_DB)
    assert calls == attempts
    assert [call.args[0] for call in sleep.await_args_list] == [0.1, 0.2][: attempts - 1]
    assert MARKER not in "".join(traceback.format_exception(error.value)) + caplog.text


def test_config_rejects_insecure_origins_and_ignores_legacy_values(monkeypatch):
    for name in (
        "DATABASE_URL",
        "GITHUB_PRIVATE_KEY_FILE",
        "GITHUB_CLIENT_SECRET",
        "GITHUB_WEBHOOK_SECRET",
    ):
        monkeypatch.setenv(name, MARKER)
    assert MARKER not in repr(Settings(_env_file=None))
    for kwargs in (
        {"environment": "production"},
        {"deployment_mode": "cloud"},
        {"openbao_url": "http://remote"},
        {"openbao_url": f"https://u:{MARKER}@openbao"},
    ):
        with pytest.raises(ValidationError) as error:
            Settings(_env_file=None, **kwargs)
        assert MARKER not in str(error.value)


async def test_provider_outage_blocks_health_and_webhook(client, provider, monkeypatch):
    monkeypatch.setattr(provider, "read", AsyncMock(side_effect=SecretUnavailable()))
    for response in (
        await client.get("/health"),
        await client.post("/github/webhook", content=b"{}"),
    ):
        assert response.status_code == 503
        assert response.json() == {"detail": "secret_unavailable"}


@pytest.mark.parametrize(
    "failure, status", [(SecretUnavailable, "retrying"), (SecretDenied, "failed")]
)
async def test_worker_secret_failure(
    app, sessions, repository, provider, monkeypatch, failure, status
):
    from sqlalchemy import select

    from kivora.models import SyncJob
    from tests.sync_helpers import run_once

    monkeypatch.setattr(provider, "read", AsyncMock(side_effect=failure()))
    assert await run_once(sessions, app.state.github)
    async with sessions() as db:
        job = await db.scalar(select(SyncJob))
        assert (job.status, job.error, job.lease_id) == (status, "secret_unavailable", None)


async def test_no_env_fallback_or_world_readable_identity(identity, monkeypatch):
    monkeypatch.setenv("GITHUB_CLIENT_SECRET", MARKER)
    (identity / "secret-id").chmod(0o644)
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: pytest.fail("unexpected request"))
    ) as http:
        with pytest.raises(SecretDenied):
            await OpenBao(http, identity, 0).read(SecretName.GITHUB_OAUTH)
