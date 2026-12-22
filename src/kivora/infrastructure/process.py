"""Process-local probes and bounded reconnect loop shared by background services."""

import asyncio
import signal
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager

import uvicorn
from fastapi import FastAPI, HTTPException
from sqlalchemy import text

from kivora.config import Settings
from kivora.db import Sessions
from kivora.infrastructure import telemetry
from kivora.secret_provider import SecretName, SecretProvider


class Server(uvicorn.Server):
    @contextmanager
    def capture_signals(self) -> Iterator[None]:
        yield


class Process:
    def __init__(self) -> None:
        self.stop = asyncio.Event()
        self.connected = False

    async def pause(self, seconds: float) -> None:
        try:
            await asyncio.wait_for(self.stop.wait(), seconds)
        except TimeoutError:
            pass

    async def run(
        self,
        settings: Settings,
        sessions: Sessions,
        provider: SecretProvider,
        secret: SecretName,
        serve: Callable[[], Awaitable[None]],
    ) -> None:
        app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
        app.get("/metrics")(telemetry.metrics)

        @app.get("/health/live")
        async def live() -> dict[str, str]:
            return {"status": "ok"}

        @app.get("/health/ready")
        async def ready() -> dict[str, str]:
            try:
                async with asyncio.timeout(3), sessions() as db:
                    await provider.read(secret)
                    await db.execute(text("SELECT 1"))
                    if self.connected:
                        return {"status": "ok"}
            except Exception:
                pass
            raise HTTPException(503, "unavailable")

        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, self.stop.set)
        server = Server(
            uvicorn.Config(
                app, host="0.0.0.0", port=settings.probe_port, access_log=False, log_level="warning"
            )
        )
        async with asyncio.TaskGroup() as group:
            group.create_task(server.serve())
            delay = 1
            try:
                while not self.stop.is_set():
                    start = loop.time()
                    try:
                        await serve()
                    except Exception as exc:
                        telemetry.errors.labels("connection").inc()
                        telemetry.log("reconnect", error=type(exc).__name__, delay=delay)
                    finally:
                        self.connected = False
                    await self.pause(delay)
                    delay = 1 if loop.time() - start > 60 else min(30, delay * 2)
            finally:
                server.should_exit = True
