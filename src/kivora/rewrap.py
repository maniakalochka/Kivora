"""Rewrap in bounded transactions. Only ciphertext and its version change."""

import argparse
import asyncio

from sqlalchemy import select
from sqlalchemy.orm import load_only

from kivora.config import Settings
from kivora.db import Sessions, database
from kivora.infrastructure.openbao import openbao
from kivora.models import Catalog, ConnectState, UserCredential
from kivora.secret_provider import InvalidSecret, SecretProvider


async def rewrap(
    sessions: Sessions, provider: SecretProvider, *, github: bool, version: int
) -> int:
    if version < 1:
        raise ValueError("Target version must be positive")
    count = 0
    models = (ConnectState, Catalog) if github else (UserCredential,)
    for model in models:
        fields = {
            ConnectState: (ConnectState.digest, ConnectState.session_digest),
            Catalog: (Catalog.installation_id, Catalog.session_digest),
            UserCredential: (UserCredential.id, UserCredential.user_id, UserCredential.kind),
        }[model]
        query = (
            select(model)
            .options(load_only(model.workspace_id, model.ciphertext, model.key_version, *fields))
            .where(model.key_version < version)
            .order_by(model.workspace_id, *fields)
            .limit(25)
            .with_for_update()
        )
        while True:
            async with sessions.begin() as db:
                rows = (await db.scalars(query)).all()
                if not rows:
                    break
                for row in rows:
                    if (
                        not isinstance(row, (ConnectState, Catalog, UserCredential))
                        or not row.ciphertext
                    ):
                        raise InvalidSecret()
                    new = await provider.rewrap(row.binding(), row.ciphertext)
                    if new.version < version:
                        raise InvalidSecret()
                    row.ciphertext = new.value
                    row.key_version = new.version
                    count += 1
    return count


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("key", choices=["github", "credentials"])
    parser.add_argument("version", type=int)
    args = parser.parse_args()
    settings = Settings()
    async with (
        openbao(settings, "rewrap") as provider,
        database(settings, provider, "rewrap") as sessions,
    ):
        count = await rewrap(sessions, provider, github=args.key == "github", version=args.version)
        print(f"Updated {count} ciphertexts")


if __name__ == "__main__":
    asyncio.run(main())
