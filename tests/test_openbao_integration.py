"""Run against a fresh, disposable Raft node. Never initialize a supplied endpoint."""

import os
import socket
import subprocess
import time
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr

from kivora.config import Settings
from kivora.infrastructure.openbao import openbao
from kivora.secret_provider import (
    InvalidSecret,
    Purpose,
    SecretContext,
    SecretDenied,
    SecretError,
    SecretName,
    SecretUnavailable,
)
from ops.openbao.admin import ROLES, Admin

pytestmark = pytest.mark.skipif(
    os.getenv("KIVORA_TEST_OPENBAO") != "1", reason="set KIVORA_TEST_OPENBAO=1 for Docker"
)


def wait_for(client, status):
    for _ in range(120):
        try:
            if client.get("sys/health").status_code == status:
                return
        except httpx.TransportError:
            pass
        time.sleep(0.25)
    pytest.fail("OpenBao did not reach the expected health state")


@pytest.fixture(scope="module")
def node(tmp_path_factory):
    root = tmp_path_factory.mktemp("approles")
    project = "kivora-test-" + uuid4().hex
    # Docker Desktop can reassign port 0 when restarting a container.
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = str(sock.getsockname()[1])

    def compose(*args):
        return subprocess.run(
            [
                "docker",
                "compose",
                "--env-file",
                os.devnull,
                "-p",
                project,
                "-f",
                "compose.yaml",
                "-f",
                "compose.operator.yaml",
                *args,
            ],
            env={**os.environ, "OPENBAO_PORT": port},
            check=True,
            stdout=subprocess.PIPE,
            text=True,
        ).stdout.strip()

    try:
        compose("up", "-d", "openbao")
        endpoint = compose("port", "openbao", "8200")
        assert endpoint.startswith("127.0.0.1:")
        origin = "http://" + endpoint
        with httpx.Client(base_url=origin + "/v1/", trust_env=False, timeout=45) as http:
            wait_for(http, 501)
            init = http.put("sys/init", json={"secret_shares": 1, "secret_threshold": 1}).json()
            wait_for(http, 503)
            http.put("sys/unseal", json={"key": init["keys"][0]}).raise_for_status()
            wait_for(http, 200)
            http.headers["X-Vault-Token"] = init["root_token"]
            admin = Admin(http)
            admin.configure()
            admin.seed_postgres()
            admin.configure()
            admin.seed_postgres()
            for role in ROLES:
                admin.issue(role, root)
            yield origin, root, admin, compose, SecretStr(init["keys"][0])
    finally:
        compose("down", "--volumes")


@pytest.fixture
def machine(node):
    origin, root, *_ = node

    def client(role):
        settings = Settings(
            _env_file=None,
            openbao_url=origin,
            openbao_identity_dir=root / role,
            openbao_retries=0,
        )
        return openbao(settings, role)

    return client


async def test_real_kv_renewal_and_permissions(node, machine):
    _, _, admin, *_ = node
    admin.request("kivora/data/rabbitmq/publisher", {"data": {"value": "publisher-test"}})
    async with machine("api") as api, machine("worker") as worker, machine("outbox") as outbox:
        password = await api.read(SecretName.API_DB)
        api._renew_at = 0
        before = api._token
        assert await api.read(SecretName.API_DB) == password
        assert before == api._token
        assert await worker.read(SecretName.WORKER_DB) != password
        assert (
            await outbox.read(SecretName.RABBITMQ_PUBLISHER)
        ).get_secret_value() == "publisher-test"
        for client, name in (
            (api, SecretName.WORKER_DB),
            (worker, SecretName.GITHUB_OAUTH),
            (outbox, SecretName.API_DB),
            (outbox, SecretName.GITHUB_KEY),
        ):
            with pytest.raises(SecretDenied):
                await client.read(name)


async def test_real_revoked_secret_id(node, machine):
    _, root, admin, *_ = node
    accessor = admin.issue("migrate", root)
    async with machine("migrate") as provider:
        await provider.read(SecretName.MIGRATE_DB)
        admin.revoke("migrate", accessor)
        admin.request("auth/token/revoke", {"token": provider._token.get_secret_value()})
        with pytest.raises(SecretDenied):
            await provider.read(SecretName.MIGRATE_DB)
        with pytest.raises(SecretError):
            await provider.read(SecretName.MIGRATE_DB)
        admin.issue("migrate", root)
        await provider.read(SecretName.MIGRATE_DB)


async def test_real_transit_isolation_rotation_and_rewrap(node, machine):
    _, _, admin, *_ = node
    ctx = SecretContext(uuid4(), Purpose.LLM, str(uuid4()))
    value = SecretStr("sensitive-test-key")
    async with (
        machine("api") as writer,
        machine("connector") as reader,
        machine("rewrap") as rotator,
    ):
        old = await writer.encrypt(ctx, value)
        assert value.get_secret_value() not in old.value
        with pytest.raises(SecretDenied):
            await writer.decrypt(ctx, old.value)
        with pytest.raises(SecretDenied):
            await rotator.decrypt(ctx, old.value)
        with pytest.raises(SecretDenied):
            await reader.encrypt(ctx, value)
        assert await reader.decrypt(ctx, old.value) == value
        for other in (
            SecretContext(uuid4(), ctx.purpose, ctx.subject),
            SecretContext(ctx.workspace_id, Purpose.AGENT, ctx.subject),
            SecretContext(ctx.workspace_id, ctx.purpose, str(uuid4())),
        ):
            with pytest.raises(InvalidSecret):
                await reader.decrypt(other, old.value)
        admin.request("transit/keys/kivora-credentials/rotate", {})
        assert await reader.decrypt(ctx, old.value) == value
        new = await rotator.rewrap(ctx, old.value)
        assert new.version == old.version + 1
        assert await reader.decrypt(ctx, new.value) == value


async def test_real_restart_sealed_and_recovery(node, machine):
    _, _, admin, compose, share = node
    async with machine("worker") as worker:
        password = await worker.read(SecretName.WORKER_DB)
        compose("restart", "openbao")
        wait_for(admin.client, 503)
        with pytest.raises(SecretUnavailable):
            await worker.read(SecretName.WORKER_DB)
        admin.client.put("sys/unseal", json={"key": share.get_secret_value()}).raise_for_status()
        wait_for(admin.client, 200)
        assert await worker.read(SecretName.WORKER_DB) == password
