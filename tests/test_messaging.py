"""Disposable full-stack tests. Never initialize or stop an existing deployment."""

import asyncio
import os
import socket
import subprocess
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select

from kivora.config import Settings
from kivora.events import SyncRequested
from kivora.infrastructure.openbao import openbao
from kivora.infrastructure.process import Process
from kivora.infrastructure.rabbitmq import RabbitPublisher, channel, consume, deliver
from kivora.infrastructure.redis import Unavailable, redis_store
from kivora.limits import SCRIPT
from kivora.models import Change, SyncJob
from kivora.outbox import dispatch
from kivora.secret_provider import SecretDenied, SecretName
from kivora.worker import handle
from ops.openbao.admin import Admin

pytestmark = pytest.mark.skipif(
    os.getenv("KIVORA_TEST_MESSAGING") != "1", reason="requires disposable Compose stack"
)


def wait_for(check, seconds=60):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            if check():
                return
        except httpx.TransportError:
            pass
        time.sleep(0.5)
    pytest.fail("Timed out waiting for service")


def port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture(scope="module")
def stack():
    project = "kivora-mq-" + uuid4().hex[:12]
    with TemporaryDirectory() as temp:
        root = Path(temp)
        ports = {name: port() for name in ("redis", "rabbitmq", "api", "openbao")}
        override = root / "ports.yaml"
        override.write_text(f"""
services:
  redis:
    ports: ["127.0.0.1:{ports["redis"]}:6379"]
  rabbitmq:
    ports: ["127.0.0.1:{ports["rabbitmq"]}:5672"]
""")

        def compose(*args, input=None):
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
                    "-f",
                    str(override),
                    *args,
                ],
                env={
                    **os.environ,
                    "IDENTITIES_DIR": temp,
                    "OPENBAO_PORT": str(ports["openbao"]),
                    "KIVORA_UID": str(os.getuid()),
                    "KIVORA_GID": str(os.getgid()),
                    "API_PORT": str(ports["api"]),
                    "DEPLOYMENT_MODE": "self-hosted",
                    "RATE_LIMITS": '{"register":2}',
                    "OUTBOX_POLL_SECONDS": "0.25",
                },
                check=True,
                input=input,
                text=True,
                stdout=subprocess.PIPE,
            ).stdout.strip()

        def sql(stmt):
            return compose(
                "exec",
                "-T",
                "db",
                "psql",
                "-XqAt",
                "-v",
                "ON_ERROR_STOP=1",
                "-U",
                "postgres",
                "kivora",
                input=stmt,
            )

        origin = f"http://127.0.0.1:{ports['openbao']}"

        def settings(role):
            return Settings(
                _env_file=None,
                openbao_url=origin,
                openbao_identity_dir=root / role,
                rabbitmq_port=ports["rabbitmq"],
                redis_port=ports["redis"],
                rabbitmq_host="127.0.0.1",
                redis_host="127.0.0.1",
            )

        try:
            compose("up", "-d", "openbao")
            with httpx.Client(base_url=origin + "/v1/", trust_env=False, timeout=60) as h:
                wait_for(lambda: h.get("sys/health").status_code == 501)
                keys = h.put("sys/init", json={"secret_shares": 1, "secret_threshold": 1}).json()
                wait_for(lambda: h.get("sys/health").status_code == 503)
                h.put("sys/unseal", json={"key": keys["keys"][0]}).raise_for_status()
                wait_for(lambda: h.get("sys/health").status_code == 200)
                h.headers["Authorization"] = "Bearer " + keys["root_token"]
                Admin(h).setup(root)
            compose("up", "-d", "--build", "--wait", "api", "rabbitmq")
            compose("run", "--rm", "-T", "--no-deps", "migrate", "alembic", "check")
            with httpx.Client(
                base_url=f"http://127.0.0.1:{ports['api']}",
                trust_env=False,
                headers={"X-Kivora": "1"},
            ) as api:
                yield compose, sql, settings, api
        finally:
            compose("down", "--volumes", "--timeout", "8")


async def test_redis_acl_ttl_and_atomicity(stack):
    _, _, settings, _ = stack
    async with (
        openbao(settings("api"), "api") as api,
        openbao(settings("worker"), "worker") as worker,
        openbao(settings("outbox"), "outbox") as outbox,
        openbao(settings("rabbitmq"), "rabbitmq") as provision,
        redis_store(settings("api"), api, "api") as first,
        redis_store(settings("api"), api, "api") as second,
        redis_store(settings("worker"), worker, "worker") as invalidator,
    ):
        key = uuid4().hex
        calls = [(first if n % 2 else second).evaluate(SCRIPT, key, 3, 5) for n in range(30)]
        assert (await asyncio.gather(*calls)).count(0) == 3
        assert await first.get(key) is None
        await first.put(key, b"ok", 1)
        assert await second.get(key) == b"ok"
        with pytest.raises(Unavailable):
            await invalidator.get(key)
        with pytest.raises(Unavailable):
            await invalidator.evaluate(SCRIPT, key, 3, 5)
        await invalidator.delete(key)
        assert await first.get(key) is None
        await second.put(key, b"expire", 1)
        await asyncio.sleep(1.1)
        assert await first.get(key) is None
        for client, name in (
            (api, SecretName.RABBITMQ_PUBLISHER),
            (worker, SecretName.REDIS_API),
            (worker, SecretName.RABBITMQ_ADMIN),
            (outbox, SecretName.RABBITMQ_WORKER),
            (provision, SecretName.GITHUB_KEY),
            (outbox, SecretName.RATE_KEY),
        ):
            with pytest.raises(SecretDenied):
                await client.read(name)


async def test_manual_ack_restart_and_competing_consumers(stack, app, remote, sessions, repository):
    compose, _, settings, _ = stack
    for path in ("pulls", "issues", "releases"):
        remote["/repos/acme/app/" + path] = []
    remote["/repos/acme/app/commits"] = [
        {
            "sha": "abc",
            "commit": {"message": "Test", "committer": {"date": "2026-01-01T00:00:00Z"}},
            "html_url": "https://github.com/acme/app/commit/abc",
        }
    ]
    cfg = settings("worker")
    async with openbao(settings("outbox"), "outbox") as publisher, openbao(cfg, "worker") as worker:
        async with channel(cfg, publisher, "publisher") as ch:
            exchange = await ch.get_exchange("events", ensure=False)
            assert await dispatch(sessions, RabbitPublisher(exchange, 5))
        await asyncio.to_thread(compose, "restart", "rabbitmq")
        await asyncio.to_thread(compose, "up", "--wait", "-d", "--no-deps", "rabbitmq")
        async with channel(cfg, worker, "worker") as ch:
            queue = await ch.get_queue("sync", ensure=False)
            message = await queue.get(timeout=5)
            event = SyncRequested.model_validate_json(message.body)
            assert set(event.model_dump()) == {
                "event_id",
                "event_type",
                "occurred_at",
                "job_id",
                "repository_id",
                "project_id",
                "schema_version",
                "workspace_id",
            }
            assert message.message_id == str(event.event_id) and message.delivery_mode == 2
            # Simulate a connection lost with an unacknowledged delivery.
        async with channel(cfg, worker, "worker") as ch:
            queue = await ch.get_queue("sync", ensure=False)
            async with asyncio.timeout(10):
                while not (again := await queue.get(fail=False)):  # noqa: ASYNC110
                    await asyncio.sleep(0.1)
            assert again.redelivered and again.body == message.body
            await again.reject(requeue=True)
        async with channel(cfg, publisher, "publisher") as ch:
            exchange = await ch.get_exchange("events", ensure=False)
            await RabbitPublisher(exchange, 5).publish(event)
        done = asyncio.Event()
        outcomes = []

        async def handler(event: SyncRequested):
            result = await handle(sessions, app.state.github, event)
            outcomes.append(result)
            if len(outcomes) == 2:
                done.set()
            return result

        processes = [Process(), Process()]
        async with asyncio.TaskGroup() as group:
            for process in processes:
                group.create_task(consume(cfg, worker, process, handler))
            async with asyncio.timeout(20):
                await done.wait()
            for process in processes:
                process.stop.set()
        assert outcomes.count("succeeded") == 1
        async with sessions() as db:
            assert (await db.scalars(select(SyncJob))).one().attempts == 1
            assert len((await db.scalars(select(Change))).all()) == 1
        async with channel(cfg, worker, "worker") as ch:
            queue = await ch.get_queue("sync", ensure=False)
            assert await queue.get(fail=False) is None


async def test_retry_after_github_rate_limit(stack, app, repository, remote, sessions):
    _, _, settings, _ = stack
    cfg = settings("worker")
    for path in ("pulls", "issues", "releases", "commits"):
        remote["/repos/acme/app/" + path] = []
    remote["/repos/acme/app/issues"] = httpx.Response(429, headers={"retry-after": "5"})
    async with (
        openbao(settings("outbox"), "outbox") as publisher,
        openbao(cfg, "worker") as worker,
        channel(cfg, publisher, "publisher") as sender,
        channel(cfg, worker, "worker") as receiver,
    ):
        pub = RabbitPublisher(await sender.get_exchange("events", ensure=False), 5)
        queue = await receiver.get_queue("sync", ensure=False)

        async def process(event: SyncRequested):
            return await handle(sessions, app.state.github, event)

        assert await dispatch(sessions, pub)
        async with queue.iterator() as messages:
            async with asyncio.timeout(18):
                message = await anext(messages)
                await deliver(message, process)
                async with sessions() as db:
                    job = (await db.scalars(select(SyncJob))).one()
                    assert job.status == "retrying" and job.attempts == 1
                assert not await dispatch(sessions, pub)
                remote["/repos/acme/app/issues"] = []
                await asyncio.sleep(5.2)
                assert await dispatch(sessions, pub)
                retry = await anext(messages)
                assert retry.body == message.body
                await deliver(retry, process)
        async with sessions() as db:
            job = (await db.scalars(select(SyncJob))).one()
            assert job.status == "succeeded" and job.attempts == 2


def test_outage_recovery_and_dlq(stack):
    compose, sql, settings, client = stack
    body = {"email": "stack@example.com", "password": uuid4().hex}
    assert client.post("/auth/register", json=body).status_code == 201
    assert client.post("/auth/register", json=body).status_code == 409
    limited = client.post("/auth/register", json=body)
    assert limited.status_code == 429 and int(limited.headers["retry-after"]) > 0
    ws = client.post("/workspaces", json={"name": "Integration"}).json()["id"]
    pid = client.post(f"/workspaces/{ws}/projects", json={"name": "Test"}).json()["id"]
    rid = uuid4()
    sql(f"""
        INSERT INTO github_installations VALUES ('{ws}',77,'acme','Organization',now());
        INSERT INTO repositories (id,workspace_id,project_id,installation_id,external_id,full_name,url,active,created_at)
        VALUES ('{rid}','{ws}','{pid}',77,101,'acme/app','https://github.com/acme/app',true,now());
    """)
    path = f"/workspaces/{ws}/projects/{pid}/repositories/{rid}/syncs"
    compose(
        "up",
        "--wait",
        "-d",
        "--no-deps",
        "--scale",
        "worker=2",
        "--scale",
        "outbox=2",
        "worker",
        "outbox",
    )
    compose("stop", "rabbitmq")
    headers = {"Idempotency-Key": str(uuid4())}
    response = client.post(path, headers=headers)
    assert response.status_code == 202, response.text
    job = response.json()["id"]
    assert sql("select count(*) from outbox where published_at is null;") == "1"
    for _ in range(2):
        assert client.get(path).json()[0]["status"] == "queued"
    assert 'kivora_cache_reads_total{result="hit"}' in client.get("/metrics").text
    compose("restart", "worker", "outbox")
    compose("start", "rabbitmq")
    # A missing App signing key is a permanent error, without a network request to GitHub.
    wait_for(lambda: client.get(path).json()[0]["status"] == "failed", 100)
    assert client.get(path).json()[0]["error"] == "secret_unavailable"
    assert sql("select count(*) from outbox where published_at is not null;") == "1"

    def dead():
        queues = compose(
            "exec",
            "-T",
            "rabbitmq",
            "rabbitmqctl",
            "list_queues",
            "-p",
            "kivora",
            "name",
            "messages_ready",
            "--silent",
        )
        return any(row.split() == ["sync.dead", "1"] for row in queues.splitlines())

    wait_for(dead)
    compose("stop", "redis")
    assert client.get("/health/live").status_code == 200
    assert client.get("/health/ready").status_code == 503
    assert client.post(path).status_code == 503
    compose("start", "redis")
    wait_for(lambda: client.get("/health").status_code == 200)
    assert client.post(path, headers=headers).json()["id"] == job
    assert len(client.get(path).json()) == 1
    compose("stop", "db")
    assert client.get("/health/ready").status_code == 503
    assert client.post(path).status_code == 503
    compose("start", "db")
    wait_for(lambda: client.get("/health/ready").status_code == 200)
    assert client.get(path).json()[0]["id"] == job
    compose("stop", "worker", "outbox")
