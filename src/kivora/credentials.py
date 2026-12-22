"""Internal interface. The caller supplies the authenticated member and owns the transaction."""

from uuid import UUID, uuid4

from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from kivora.models import Membership, UserCredential
from kivora.secret_provider import Purpose, SecretDenied, SecretProvider


async def store_credential(
    db: AsyncSession, provider: SecretProvider, member: Membership, kind: Purpose, value: SecretStr
) -> UUID:
    if kind in (Purpose.GITHUB_PKCE, Purpose.GITHUB_OAUTH):
        raise SecretDenied()
    record = UserCredential(
        id=uuid4(), workspace_id=member.workspace_id, user_id=member.user_id, kind=kind.value
    )
    encrypted = await provider.encrypt(record.binding(), value)
    record.ciphertext = encrypted.value
    record.key_version = encrypted.version
    db.add(record)
    await db.flush()
    return record.id


async def load_credential(
    db: AsyncSession,
    provider: SecretProvider,
    member: Membership,
    kind: Purpose,
    credential_id: UUID,
) -> SecretStr:
    record = await db.scalar(
        select(UserCredential).where(
            UserCredential.id == credential_id,
            UserCredential.workspace_id == member.workspace_id,
            UserCredential.user_id == member.user_id,
            UserCredential.kind == kind.value,
        )
    )
    if record is None:
        raise SecretDenied()
    return await provider.decrypt(record.binding(), record.ciphertext)
