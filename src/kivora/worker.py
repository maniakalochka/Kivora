import asyncio
import logging
from contextlib import suppress

import httpx
from sqlalchemy import delete

from kivora.config import Settings
from kivora.db import Sessions, database, now
from kivora.github.client import GitHub, GitHubError
from kivora.infrastructure.openbao import openbao
from kivora.models import Catalog, ConnectState, Login
from kivora.secret_provider import SecretError, SecretUnavailable
from kivora.sync.queue import LostLease, claim, fail
from kivora.sync.service import synchronize

log = logging.getLogger(__name__)


async def run_once(sessions: Sessions, gh: GitHub) -> bool:
    task = await claim(sessions)
    if task is None:
        return False
    with suppress(LostLease):
        try:
            await synchronize(sessions, gh, task)
        except LostLease:
            raise
        except SecretError as exc:
            await fail(
                sessions,
                task,
                GitHubError("secret_unavailable", retry=isinstance(exc, SecretUnavailable)),
            )
        except GitHubError as exc:
            await fail(sessions, task, exc)
        except Exception as exc:
            log.error("Sync %s failed (%s)", task.job_id, type(exc).__name__)
            await fail(sessions, task, GitHubError("internal_error", retry=True))
    return True


async def cleanup(sessions: Sessions) -> None:
    async with sessions.begin() as db:
        for model in (Catalog, ConnectState, Login):
            await db.execute(delete(model).where(model.expires_at < now()))


async def main() -> None:
    settings = Settings()
    loop = asyncio.get_running_loop()
    next_cleanup = 0.0
    async with (
        openbao(settings, "worker") as provider,
        database(settings, provider, "worker") as sessions,
        httpx.AsyncClient(timeout=20, trust_env=False) as http,
    ):
        gh = GitHub(settings, http, provider)
        while True:
            try:
                if loop.time() >= next_cleanup:
                    await cleanup(sessions)
                    next_cleanup = loop.time() + 300
                if await run_once(sessions, gh):
                    continue
            except Exception as exc:
                log.error("Worker iteration failed (%s)", type(exc).__name__)
            await asyncio.sleep(settings.worker_poll_seconds)


if __name__ == "__main__":
    asyncio.run(main())
