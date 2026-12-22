import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack, asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy import text
from starlette.responses import Response

from kivora import auth, history, repositories, workspaces
from kivora.config import Settings
from kivora.db import DB, Sessions, database
from kivora.github import connect, webhooks
from kivora.github.client import GitHub, GitHubError
from kivora.infrastructure.openbao import openbao
from kivora.secret_provider import Provider, SecretError, SecretName, SecretProvider
from kivora.sync import api as sync_api


def create_app(
    settings: Settings | None = None,
    sessions: Sessions | None = None,
    provider: SecretProvider | None = None,
) -> FastAPI:
    config = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with AsyncExitStack() as stack:
            secrets = provider or await stack.enter_async_context(openbao(config, "api"))
            app.state.provider = secrets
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
        response = await call_next(request)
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

    @app.get("/health")
    async def health(db: DB, secrets: Provider) -> dict[str, str]:
        await secrets.read(SecretName.API_DB)
        await db.execute(text("SELECT 1"))
        return {"status": "ok"}

    return app


app = create_app()
