"""One-shot containers. Only server-native password verifiers leave the process."""

import asyncio
import base64
import hashlib
import json
import os
import secrets
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

from kivora.config import Settings
from kivora.infrastructure.openbao import openbao
from kivora.secret_provider import SecretName, SecretProvider

DIRECTORY = Path("/run/bootstrap")


def install(filename: str, content: str, uid: int) -> None:
    with NamedTemporaryFile(dir=DIRECTORY, mode="w", delete=False) as file:
        file.write(content)
        file.flush()
        os.fchmod(file.fileno(), 0o400)
        os.chown(file.name, uid, -1)
    os.replace(file.name, DIRECTORY / filename)


async def rabbitmq(provider: SecretProvider) -> None:
    users = []
    for role in ("admin", "publisher", "worker"):
        password = await provider.read(SecretName("rabbitmq/" + role))
        salt = secrets.token_bytes(4)
        digest = hashlib.sha256(salt + password.get_secret_value().encode()).digest()
        users.append(
            {
                "name": role,
                "password_hash": base64.b64encode(salt + digest).decode(),
                "hashing_algorithm": "rabbit_password_hashing_sha256",
                "tags": ["administrator"] if role == "admin" else [],
            }
        )
    definitions = {
        "vhosts": [{"name": "kivora"}],
        "users": users,
        "permissions": [
            dict(user="admin", vhost="kivora", configure=".*", read=".*", write=".*"),
            dict(user="publisher", vhost="kivora", configure="^$", read="^$", write="^events$"),
            dict(user="worker", vhost="kivora", configure="^$", read="^sync$", write="^$"),
        ],
        "exchanges": [
            dict(
                name="events",
                vhost="kivora",
                type="direct",
                durable=True,
                auto_delete=False,
                internal=False,
                arguments={},
            )
        ],
        "queues": [
            dict(
                name="sync",
                vhost="kivora",
                durable=True,
                auto_delete=False,
                arguments={
                    "x-queue-type": "quorum",
                    "x-delivery-limit": -1,
                    "x-dead-letter-exchange": "",
                    "x-dead-letter-routing-key": "sync.dead",
                    "x-dead-letter-strategy": "at-least-once",
                    "x-overflow": "reject-publish",
                },
            ),
            dict(
                name="sync.dead",
                vhost="kivora",
                durable=True,
                auto_delete=False,
                arguments={"x-queue-type": "quorum"},
            ),
        ],
        "bindings": [
            dict(
                vhost="kivora",
                source="events",
                destination="sync",
                destination_type="queue",
                routing_key="repository.sync.requested",
                arguments={},
            )
        ],
    }
    await asyncio.to_thread(install, "definitions.json", json.dumps(definitions), 100)


async def redis(provider: SecretProvider) -> None:
    lines = ["user default off resetpass -@all"]
    for name, rights in {
        "api": "~kivora:v1:cache:* ~kivora:v1:limit:* +get +set +del +eval +time +hget +hset +pexpire",
        "worker": "~kivora:v1:cache:* +del",
    }.items():
        password = await provider.read(SecretName("redis/" + name))
        digest = hashlib.sha256(password.get_secret_value().encode()).hexdigest()
        lines.append(f"user {name} on #{digest} -@all +ping {rights}")
    await asyncio.to_thread(install, "users.acl", "\n".join(lines) + "\n", 999)


async def main(role: str) -> None:
    async with openbao(Settings(), role) as provider:
        await {"rabbitmq": rabbitmq, "redis": redis}[role](provider)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
