import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from uuid import uuid4

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import Response

from kivora import auth, history, repositories, workspaces
from kivora.config import Settings
from kivora.db import DB, Sessions, database
from kivora.github import connect, webhooks
from kivora.github.client import GitHub, GitHubError
from kivora.infrastructure import telemetry
from kivora.infrastructure.openbao import openbao
from kivora.infrastructure.redis import Store, Unavailable, redis_store
from kivora.limits import Limiter, limit
from kivora.secret_provider import Provider, SecretError, SecretName, SecretProvider
from kivora.sync import api as sync_api
from kivora.sync.history import JobHistory


def create_app(
    settings: Settings | None = None,
    sessions: Sessions | None = None,
    provider: SecretProvider | None = None,
    store: Store | None = None,
) -> FastAPI:
    config = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with AsyncExitStack() as stack:
            secrets = provider or await stack.enter_async_context(openbao(config, "api"))
            app.state.provider = secrets
            app.state.store = store or await stack.enter_async_context(
                redis_store(config, secrets, "api")
            )
            app.state.history = JobHistory(app.state.store)
            app.state.limiter = Limiter(
                app.state.store, await secrets.read(SecretName.RATE_KEY), config.rate_limits
            )
            app.state.sessions = sessions or await stack.enter_async_context(
                database(config, secrets, "api")
            )
            http = await stack.enter_async_context(httpx.AsyncClient(timeout=20, trust_env=False))
            app.state.github = GitHub(config, http, secrets)
            yield

    app = FastAPI(title="Kivora", lifespan=lifespan)
    app.state.settings = config
    app.state.hash_slots = asyncio.Semaphore(4)
    app.include_router(auth.router)
    app.include_router(workspaces.router)

    app.include_router(connect.router)
    app.include_router(webhooks.router)
    app.include_router(repositories.router)
    app.include_router(sync_api.router)
    app.include_router(history.router)

    @app.middleware("http")
    async def private_responses(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        request.state.correlation_id = uuid4()
        request.state.ip = request.client.host if request.client else "unknown"
        try:
            if request.url.path not in {
                "/health",
                "/health/live",
                "/health/ready",
                "/metrics",
                "/github/webhook",
            }:
                await limit(request, "public", request.state.ip)
                if request.method == "POST" and request.url.path in {
                    "/auth/login",
                    "/auth/register",
                }:
                    await limit(
                        request,
                        "registration" if request.url.path == "/auth/register" else "login",
                        request.state.ip,
                    )
            response = await call_next(request)
        except HTTPException as exc:
            response = JSONResponse(
                {"detail": exc.detail}, status_code=exc.status_code, headers=exc.headers
            )
        except (Unavailable, SQLAlchemyError, OSError, TimeoutError) as exc:
            telemetry.log(
                "unavailable", correlation_id=request.state.correlation_id, error=type(exc).__name__
            )
            response = JSONResponse({"detail": "temporarily_unavailable"}, status_code=503)
        # Only browser navigations return to the configured UI. Never forward OAuth
        # parameters or override the setup redirect to GitHub.
        if (
            config.frontend_url
            and request.method == "GET"
            and request.url.path in {"/github/setup", "/github/callback"}
            and "text/html" in request.headers.get("accept", "")
            and response.status_code != 303
        ):
            response = RedirectResponse(
                f"{config.frontend_url.rstrip('/')}/github/return?status={response.status_code}",
                status_code=303,
            )
        response.headers["X-Request-ID"] = str(request.state.correlation_id)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @app.exception_handler(SecretError)
    async def secret_error(request: Request, exc: SecretError) -> JSONResponse:
        return JSONResponse({"detail": "secret_unavailable"}, status_code=503)

    @app.exception_handler(GitHubError)
    async def github_error(request: Request, exc: GitHubError) -> JSONResponse:
        status = {
            "rate_limited": 429,
            "authorization_failed": 403,
            "access_denied": 403,
            "app_not_configured": 503,
            "invalid_app_key": 503,
        }.get(exc.code, 502)
        return JSONResponse(
            {"detail": exc.code},
            status_code=status,
            headers={"Retry-After": str(exc.delay)} if exc.delay else None,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        # FastAPI's default response can echo submitted passwords and OAuth codes.
        return JSONResponse(
            status_code=422,
            content={
                "detail": [{"loc": error["loc"], "type": error["type"]} for error in exc.errors()]
            },
        )

    app.get("/metrics", include_in_schema=False)(telemetry.metrics)

    @app.get("/health/live")
    async def live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/ready")
    @app.get("/health")
    async def health(db: DB, secrets: Provider) -> dict[str, str]:
        async with asyncio.timeout(1.8):
            await secrets.read(SecretName.API_DB)
            await app.state.store.ping()
            await db.execute(text("SELECT 1"))
        return {"status": "ok"}

    return app


app = create_app()
