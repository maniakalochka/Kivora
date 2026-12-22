import asyncio

import httpx
from sqlalchemy import delete
from sqlalchemy.exc import SQLAlchemyError

from kivora.config import Settings
from kivora.db import Sessions, database, now
from kivora.events import Outcome, SyncRequested
from kivora.github.client import GitHub, GitHubError
from kivora.infrastructure import telemetry
from kivora.infrastructure.openbao import openbao
from kivora.infrastructure.process import Process
from kivora.infrastructure.rabbitmq import consume
from kivora.models import Catalog, ConnectState, Login
from kivora.secret_provider import SecretError, SecretName, SecretUnavailable
from kivora.sync.queue import LostLease, claim, fail
from kivora.sync.service import synchronize


async def handle(sessions: Sessions, gh: GitHub, event: SyncRequested) -> Outcome:
    task = await claim(sessions, event)
    if isinstance(task, Outcome):
        return task
    try:
        await synchronize(sessions, gh, task)
    except LostLease, SQLAlchemyError:
        raise  # No ACK. A fresh delivery rechecks the owner and deadline.
    except SecretError as exc:
        return await fail(
            sessions,
            task,
            GitHubError("secret_unavailable", retry=isinstance(exc, SecretUnavailable)),
        )
    except GitHubError as exc:
        return await fail(sessions, task, exc)
    except Exception as exc:
        telemetry.log("sync_error", job_id=task.job_id, error=type(exc).__name__)
        return await fail(sessions, task, GitHubError("internal_error", retry=True))
    return Outcome.SUCCEEDED


async def cleanup(sessions: Sessions, process: Process) -> None:
    while not process.stop.is_set():
        try:
            async with sessions.begin() as db:
                for model in (Catalog, ConnectState, Login):
                    await db.execute(delete(model).where(model.expires_at < now()))
        except Exception:
            telemetry.errors.labels("cleanup").inc()
        await process.pause(300)


async def main() -> None:
    settings = Settings()
    process = Process()
    async with (
        openbao(settings, "worker") as provider,
        database(settings, provider, "worker") as sessions,
        httpx.AsyncClient(timeout=20, trust_env=False) as http,
        asyncio.TaskGroup() as group,
    ):
        gh = GitHub(settings, http, provider)

        async def handler(event: SyncRequested) -> Outcome:
            return await handle(sessions, gh, event)

        async def serve() -> None:
            await consume(settings, provider, process, handler)

        group.create_task(cleanup(sessions, process))
        await process.run(settings, sessions, provider, SecretName.RABBITMQ_WORKER, serve)


if __name__ == "__main__":
    asyncio.run(main())
