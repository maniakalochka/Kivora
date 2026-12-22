from kivora.infrastructure.redis import Unavailable


async def test_login_keys_and_cooldown(app, client):
    store = app.state.store
    body = {"email": "Test@example.com", "password": "secret-example-password"}
    store.evaluate.side_effect = lambda script, key, *args: 17 if key.startswith("identity:") else 0
    result = await client.post("/auth/login", json=body)
    assert result.status_code == 429 and result.headers["retry-after"] == "17"
    assert result.json() == {"detail": {"code": "rate_limit_exceeded", "retry_after": 17}}
    key = store.evaluate.call_args.args[1]
    assert "example" not in key
    await client.post(
        "/auth/login",
        json={**body, "email": body["email"].upper()},
        headers={"X-Forwarded-For": "203.0.113.1"},
    )
    assert store.evaluate.call_args.args[1] == key


async def test_fail_closed_and_independent_webhook(client, app):
    store = app.state.store
    store.evaluate.side_effect = Unavailable
    store.ping.side_effect = Unavailable
    for path in ("/auth/register", "/auth/login"):
        assert (await client.post(path, json={})).status_code == 503
    assert (await client.get("/health/live")).status_code == 200
    assert (await client.get("/health/ready")).status_code == 503
    assert (await client.post("/github/webhook", content=b"{}")).status_code == 403


async def test_expensive_operations_are_separate(client, app, repository):
    store = app.state.store
    store.evaluate.side_effect = lambda script, key, *args: (
        7 if key.split(":")[0] in ("manual", "file", "diff") else 0
    )
    assert (await client.post(repository + "/syncs")).status_code == 429
    for path in ("/file?path=x", "/pulls/1/diff"):
        assert (await client.get(repository + path)).status_code == 429
    assert (await client.get(repository + "/syncs")).status_code == 200
