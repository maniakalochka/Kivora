import asyncio
import time
from collections.abc import AsyncIterator
from typing import Annotated, Any

import httpx
import jwt
from fastapi import Depends, Request
from pydantic import BaseModel, SecretStr, ValidationError

from kivora.config import Settings
from kivora.secret_provider import SecretName, SecretProvider

API = "https://api.github.com"
TOKEN_URL = "https://github.com/login/oauth/access_token"
READ = {"contents": "read", "pull_requests": "read", "issues": "read", "metadata": "read"}
type Object = dict[str, Any]


class GitHubError(Exception):
    """Only these stable codes, never response bodies or tokens, may reach clients/jobs."""

    def __init__(self, code: str, *, retry: bool = False, delay: int = 0):
        self.code = code
        self.retry = retry
        self.delay = delay
        super().__init__(code)


def check_status(response: httpx.Response) -> None:
    status = response.status_code
    if status == 200 or status == 201:
        return
    headers = response.headers
    if status in {403, 429} and (
        status == 429
        or "retry-after" in headers
        or headers.get("x-ratelimit-remaining") == "0"
        or "rate limit" in response.text.lower()
    ):
        waits = []
        if (after := headers.get("retry-after", "")).isdecimal():
            waits.append(int(after))
        if (
            headers.get("x-ratelimit-remaining") == "0"
            and (reset := headers.get("x-ratelimit-reset", "")).isdecimal()
        ):
            waits.append(int(reset) - int(time.time()) + 1)
        raise GitHubError("rate_limited", retry=True, delay=max(waits, default=60))
    if status == 404:
        raise GitHubError("not_found")
    if status in {401, 403}:
        raise GitHubError("access_denied")
    if status == 409 and "git repository is empty" in response.text.casefold():
        raise GitHubError("empty_repository")
    if status == 413:
        raise GitHubError("too_large")
    if status == 206:
        raise GitHubError("partial_response")
    raise GitHubError(f"http_{status}", retry=status >= 500 or status in {408, 202})


def parse[T: BaseModel](model: type[T], value: Any) -> T:
    try:
        return model.model_validate(value)
    except ValidationError:
        raise GitHubError("incomplete_response") from None


def app_jwt(settings: Settings, key: SecretStr) -> str:
    if not settings.github_client_id:
        raise GitHubError("app_not_configured")
    timestamp = int(time.time())
    try:
        return jwt.encode(
            {"iat": timestamp - 60, "exp": timestamp + 540, "iss": settings.github_client_id},
            key.get_secret_value(),
            algorithm="RS256",
        )
    except OSError, ValueError, TypeError, jwt.PyJWTError:
        raise GitHubError("invalid_app_key") from None


class GitHub:
    def __init__(self, settings: Settings, client: httpx.AsyncClient, provider: SecretProvider):
        self.provider = provider
        self.settings = settings
        self.client = client

    async def request(
        self,
        url: str,
        token: str = "",
        *,
        body: Object | None = None,
        params: dict[str, str] | None = None,
        limit: int = 32 * 1024 * 1024,
    ) -> httpx.Response:
        if url.startswith("/"):
            url = API + url
        target = httpx.URL(url)
        if url != TOKEN_URL and (
            target.scheme != "https"
            or target.host != "api.github.com"
            or target.port is not None
            or target.userinfo
        ):
            raise GitHubError("invalid_pagination_url")
        headers = {
            "Accept": "application/json" if url == TOKEN_URL else "application/vnd.github+json",
            "X-GitHub-Api-Version": self.settings.github_api_version,
        }
        if token:
            headers["Authorization"] = "Bearer " + token
        try:
            async with (
                asyncio.timeout(45),
                self.client.stream(
                    "POST" if body is not None else "GET",
                    target,
                    headers=headers,
                    params=params,
                    json=body,
                    follow_redirects=False,
                ) as response,
            ):
                data = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(data) + len(chunk) > limit:
                        raise GitHubError("too_large")
                    data.extend(chunk)
                result = httpx.Response(
                    response.status_code,
                    headers={
                        key: value
                        for key, value in response.headers.items()
                        if key.lower() not in {"content-encoding", "content-length"}
                    },
                    content=bytes(data),
                )
                check_status(result)
                return result
        except httpx.HTTPError, TimeoutError:
            raise GitHubError("network_error", retry=True) from None

    @staticmethod
    def json(response: httpx.Response) -> Any:
        try:
            return response.json()
        except ValueError:
            raise GitHubError("invalid_json", retry=True) from None

    async def obj(
        self,
        url: str,
        token: str = "",
        *,
        body: Object | None = None,
        params: dict[str, str] | None = None,
        limit: int = 32 * 1024 * 1024,
    ) -> Object:
        value = self.json(await self.request(url, token, body=body, params=params, limit=limit))
        if not isinstance(value, dict):
            raise GitHubError("incomplete_response")
        return value

    async def pages(
        self, path: str, token: str, *, key: str | None = None, params: dict[str, str] | None = None
    ) -> AsyncIterator[list[Object]]:
        url = path
        query: dict[str, str] | None = {"per_page": "100", **(params or {})}
        seen: set[str] = set()
        count = 0
        while url:
            if url in seen or not (url.startswith("/") or url.startswith(API + "/")):
                raise GitHubError("invalid_pagination_url")
            seen.add(url)
            response = await self.request(url, token, params=query)
            query = None
            value = self.json(response)
            rows = value.get(key) if key and isinstance(value, dict) else value
            if (
                not isinstance(rows, list)
                or (key and not isinstance(value, dict))
                or not all(isinstance(row, dict) for row in rows)
            ):
                raise GitHubError("incomplete_response")
            count += len(rows)
            next_link = response.links.get("next")
            if next_link and not next_link.get("url"):
                raise GitHubError("invalid_pagination_url")
            url = next_link["url"] if next_link else ""
            if (
                key
                and not url
                and isinstance(value.get("total_count"), int)
                and count < value["total_count"]
            ):
                raise GitHubError("incomplete_response", retry=True)
            yield rows

    async def exchange(self, code: str, verifier: str) -> str:
        value = await self.obj(
            TOKEN_URL,
            body={
                "client_id": self.settings.github_client_id,
                "client_secret": (
                    await self.provider.read(SecretName.GITHUB_OAUTH)
                ).get_secret_value(),
                "code": code,
                "code_verifier": verifier,
                "redirect_uri": self.settings.public_url.rstrip("/") + "/github/callback",
            },
        )
        if not isinstance(value.get("access_token"), str) or not value["access_token"]:
            raise GitHubError("authorization_failed")
        return str(value["access_token"])

    async def installation_token(self, installation_id: int, repository_ids: list[int]) -> str:
        if not repository_ids:
            raise GitHubError("repository_required")
        key = await self.provider.read(SecretName.GITHUB_KEY)
        signed = await asyncio.to_thread(app_jwt, self.settings, key)
        result = await self.obj(
            f"/app/installations/{installation_id}/access_tokens",
            signed,
            body={"repository_ids": repository_ids, "permissions": READ},
        )
        if not isinstance(result.get("token"), str) or not result["token"]:
            raise GitHubError("token_unavailable")
        return str(result["token"])


def github(request: Request) -> GitHub:
    client: GitHub = request.app.state.github
    return client


GitHubClient = Annotated[GitHub, Depends(github)]
