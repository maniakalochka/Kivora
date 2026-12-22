import hashlib
import hmac
import json
from uuid import uuid4

from sqlalchemy import select

from kivora.models import Delivery, SyncJob
from tests.sync_helpers import claim


def signed(body, event="push"):
    signature = hmac.new(b"webhook-test", body, hashlib.sha256).hexdigest()
    return {
        "X-Hub-Signature-256": "sha256=" + signature,
        "X-GitHub-Event": event,
        "X-GitHub-Delivery": str(uuid4()),
    }


async def test_webhook_signing_and_replay(client, sessions, repository):
    body = b'{"installation":{"id":77},"repository":{"id":101}}'
    headers = signed(body)
    url = "/github/webhook"
    assert (await client.post(url, content=body)).status_code == 403
    assert (await client.post(url, headers=headers, content=body + b" ")).status_code == 403
    assert (await client.post(url, headers=headers, content=body)).json() == {"duplicate": False}
    await claim(sessions)
    assert (await client.post(url, headers=headers, content=body)).json() == {"duplicate": True}
    other = body.replace(b"77", b"55")
    await client.post(url, headers=signed(other), content=other)
    async with sessions() as db:
        assert len((await db.scalars(select(Delivery))).all()) == 2
        assert not (await db.scalar(select(SyncJob))).rerun
    await client.post(url, headers=signed(body), content=body)
    async with sessions() as db:
        assert (await db.scalar(select(SyncJob))).rerun


async def test_repository_removal_revokes_access(client, sessions, repository, project, workspace):
    await claim(sessions)
    body = json.dumps(
        {"action": "removed", "installation": {"id": 77}, "repositories_removed": [{"id": 101}]}
    ).encode()
    result = await client.post(
        "/github/webhook", content=body, headers=signed(body, "installation_repositories")
    )
    assert result.status_code == 202
    assert not (await client.get(project + "/repositories")).json()[0]["active"]
    assert (await client.post(repository + "/syncs")).status_code == 404
    assert (await client.get(workspace + "/github/available")).json() == []
    async with sessions() as db:
        job = await db.scalar(select(SyncJob))
        assert job.status == "failed" and job.lease_id is None
