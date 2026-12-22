import asyncio
import base64
import re
import ssl
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any

import httpx
from pydantic import SecretStr

from kivora.config import Settings
from kivora.secret_provider import (
    Ciphertext,
    InvalidSecret,
    Purpose,
    SecretContext,
    SecretDenied,
    SecretError,
    SecretName,
    SecretProvider,
    SecretUnavailable,
)

type Object = dict[str, Any]


def _string(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise InvalidSecret()
    return value


def _object(value: object) -> Object:
    if not isinstance(value, dict):
        raise InvalidSecret()
    return value


def _credentials(directory: Path) -> dict[str, str]:
    try:
        fields = {}
        for name in ("role-id", "secret-id"):
            path = directory / name
            if path.is_symlink() or path.stat().st_mode & 0o077:
                raise SecretDenied()
            fields[name.replace("-", "_")] = _string(path.read_text().strip())
        return fields
    except OSError, UnicodeError:
        pass
    raise SecretDenied()


def _encode(value: str) -> str:
    return base64.b64encode(value.encode()).decode("ascii")


class OpenBao:
    """One client and one renewable AppRole token per process and event loop."""

    def __init__(self, http: httpx.AsyncClient, directory: Path, retries: int):
        self._http = http
        self._directory = directory
        self._retries = retries
        self._lock = asyncio.Lock()
        self._token: SecretStr | None = None
        self._renew_at = self._expires_at = 0.0

    async def _request(
        self, path: str, body: Object | None = None, token: SecretStr | None = None
    ) -> Object:
        headers = {"Authorization": "Bearer " + token.get_secret_value()} if token else {}
        for attempt in range(self._retries + 1):
            if attempt:
                await asyncio.sleep(0.1 * 2 ** (attempt - 1))
            try:
                result = await self._http.request(
                    "GET" if body is None else "POST", path, json=body, headers=headers
                )
            except httpx.TransportError:
                continue
            except httpx.HTTPError, ValueError, UnicodeError:
                break
            if result.status_code in (401, 403):
                raise SecretDenied()
            if result.status_code in (408, 429, 500, 502, 503, 504):
                continue
            if result.status_code == 204:
                return {}
            if result.status_code != 200:
                raise InvalidSecret()
            try:
                return _object(result.json())
            except ValueError:
                pass
            raise InvalidSecret()
        raise SecretUnavailable()

    async def _authenticate(self) -> SecretStr:
        async with self._lock:
            now = time.monotonic()
            if self._token and now < self._renew_at:
                return self._token
            token, self._token = self._token, None
            if token and now < self._expires_at:
                response = await self._request("auth/token/renew-self", {}, token)
            else:
                inputs = await asyncio.to_thread(_credentials, self._directory)
                response = await self._request("auth/approle/login", inputs)
            auth = _object(response.get("auth"))
            ttl = auth.get("lease_duration")
            if type(ttl) is not int or ttl <= 0:
                raise InvalidSecret()
            self._expires_at = now + ttl
            self._renew_at = now + ttl * 0.75 if auth.get("renewable") is True else self._expires_at
            self._token = SecretStr(_string(auth.get("client_token")))
            return self._token

    async def close(self) -> None:
        token, self._token = self._token, None
        if token:
            with suppress(SecretError):
                await self._request("auth/token/revoke-self", {}, token)

    async def _data(self, path: str, body: Object | None = None) -> Object:
        token = await self._authenticate()
        try:
            response = await self._request(path, body, token)
        except SecretDenied:
            # Never replay a denied operation. Re-read the mounted identity on next use.
            if token is self._token:
                self._token = None
            raise
        return _object(response.get("data"))

    async def read(self, name: SecretName) -> SecretStr:
        data = await self._data(f"kivora/data/{name.value}")
        return SecretStr(_string(_object(data.get("data")).get("value")))

    async def _transit(self, operation: str, context: SecretContext, **payload: str) -> Object:
        github = context.purpose in (Purpose.GITHUB_OAUTH, Purpose.GITHUB_PKCE)
        key = "kivora-github" if github else "kivora-credentials"
        binding = f"kivora:v1:{context.workspace_id}:{context.purpose.value}:{context.subject}"
        return await self._data(
            f"transit/{operation}/{key}", {"context": _encode(binding), **payload}
        )

    @staticmethod
    def _ciphertext(data: Object) -> Ciphertext:
        value = _string(data.get("ciphertext"))
        match = re.fullmatch(r"(?:vault|bao):v([1-9][0-9]{0,8}):[A-Za-z0-9+/=]+", value)
        if not match:
            raise InvalidSecret()
        return Ciphertext(value, int(match[1]))

    async def encrypt(self, context: SecretContext, value: SecretStr) -> Ciphertext:
        plaintext = _encode(_string(value.get_secret_value()))
        return self._ciphertext(await self._transit("encrypt", context, plaintext=plaintext))

    async def decrypt(self, context: SecretContext, value: str) -> SecretStr:
        data = await self._transit("decrypt", context, ciphertext=value)
        encoded = _string(data.get("plaintext"))
        try:
            return SecretStr(_string(base64.b64decode(encoded, validate=True).decode()))
        except ValueError:
            pass
        raise InvalidSecret()

    async def rewrap(self, context: SecretContext, value: str) -> Ciphertext:
        return self._ciphertext(await self._transit("rewrap", context, ciphertext=value))


@asynccontextmanager
async def openbao(settings: Settings, role: str) -> AsyncIterator[SecretProvider]:
    directory = settings.openbao_identity_dir or Path("secrets/openbao") / role
    verify = await asyncio.to_thread(ssl.create_default_context, cafile=settings.openbao_ca)
    async with httpx.AsyncClient(
        base_url=settings.openbao_url.rstrip("/") + "/v1/",
        timeout=settings.openbao_timeout,
        limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
        follow_redirects=False,
        trust_env=False,
        verify=verify,
    ) as http:
        provider = OpenBao(http, directory, settings.openbao_retries)
        try:
            yield provider
        finally:
            await provider.close()
