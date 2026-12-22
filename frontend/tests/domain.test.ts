import assert from 'node:assert/strict'
import { test } from 'node:test'
import { changesQuery, githubUrl, invalidCredentials, isActive, isUUID } from '../src/domain.ts'
import { pollInterval, statusLabels } from '../src/domain.ts'
import { ApiError, request, remaining, jobError } from '../src/api.ts'

test('History uses both local dates, even across a DST change', () => {
  const zone = process.env.TZ
  try {
    process.env.TZ = 'America/New_York'
    const params = new URLSearchParams(changesQuery('abc', 'pull', '2026-03-08', '2026-03-08', 1))
    assert.deepEqual(Object.fromEntries(params), {
      repository_id: 'abc',
      kind: 'pull',
      since: '2026-03-08T05:00:00.000Z',
      until: '2026-03-09T04:00:00.000Z',
      limit: '25',
      offset: '25',
    })
    assert.equal(changesQuery('', '', '', '', 0), 'limit=25&offset=0')
  } finally {
    if (zone === undefined) delete process.env.TZ
    else process.env.TZ = zone
  }
})

test('External links use GitHub HTTPS only', () => {
  const good = 'https://github.com/example/a/pull/1'
  assert.equal(githubUrl(good), good)
  for (const url of [
    'not a url',
    'http://github.com/',
    'javascript:alert(1)',
    '//github.com',
    'https://github.com.example.org',
    'https://a@github.com',
    'https://github.com@evil.com',
    'blob:https://github.com/123',
  ]) {
    assert.equal(githubUrl(url), undefined)
  }
})

test('Password limits count Unicode code points, UUID uses the canonical form', () => {
  const email = 'dev@example.com'
  for (const length of [12, 256]) assert.equal(invalidCredentials(email, '🔐'.repeat(length)), undefined)
  for (const length of [11, 257]) assert.ok(invalidCredentials(email, '🔐'.repeat(length)))
  assert.ok(invalidCredentials('bad@', '123456789012'))
  assert.ok(isUUID('f74d96b8-1ea5-4e1d-8eed-b5db028f63c4'))
  assert.equal(isUUID('a-b-c-d-e'), false)
})

test('Only pending sync states need polling', () => {
  assert.ok(isActive('queued') && isActive('running') && isActive('retrying'))
  assert.ok(!isActive('succeeded') && !isActive('failed') && !isActive())
})

test('Session requests use same-origin credentials and protect writes', async (t) => {
  const calls = t.mock.method(globalThis, 'fetch', async () => new Response(null, { status: 204 }))
  for (const method of ['GET', 'POST', 'DELETE'] as const) {
    assert.equal(await request('/auth/login', method), undefined)
    const options = calls.mock.calls.at(-1)?.arguments[1] as RequestInit
    assert.equal(options.credentials, 'same-origin')
    assert.equal(options.method, method)
    assert.equal(new Headers(options.headers).get('X-Kivora'), method === 'GET' ? null : '1')
  }
})

test('Validation and authentication errors are localized without echoing input', () => {
  assert.match(new ApiError(422, [{ loc: ['body', 'email'] }]).message, /почты/)
  assert.match(new ApiError(401, 'Invalid credentials').message, /пароль/)
  assert.match(new ApiError(503, 'app_not_configured').message, /GitHub App/)
  assert.doesNotMatch(new ApiError(403, 'sensitive').message, /sensitive/)
})

test('Job labels, active polling and terminal states', () => {
  assert.equal(statusLabels.succeeded, 'Успешно')
  assert.equal(statusLabels.failed, 'Ошибка')
  for (const state of ['queued', 'running', 'retrying'] as const) {
    assert.equal(pollInterval(state, null), 4000)
    assert.equal(pollInterval(state, new ApiError(429)), false)
  }
  for (const state of ['failed', 'succeeded'] as const) assert.equal(pollInterval(state, null), false)
  assert.doesNotMatch(jobError('internal-url'), /internal-url/)
})

test('A rejected sync honors Retry-After and never retries automatically', async (t) => {
  const key = crypto.randomUUID()
  const mock = t.mock.method(globalThis, 'fetch', async () =>
    Response.json(
      { detail: { code: 'rate_limit_exceeded', retry_after: 45 } },
      { status: 429, headers: { 'Retry-After': '12' } },
    ),
  )
  await assert.rejects(request('/syncs', 'POST', undefined, undefined, key), (error) => {
    assert.ok(error instanceof ApiError)
    assert.equal(remaining(error), 12)
    assert.match(error.message, /Слишком много/)
    return true
  })
  assert.equal(mock.mock.callCount(), 1)
  const options = mock.mock.calls[0]?.arguments[1] as RequestInit
  assert.equal(new Headers(options.headers).get('Idempotency-Key'), key)
  assert.equal(remaining(new ApiError(429, { retry_after: 31 })), 31)
})

test('Service outage and connection loss are safe to display', async (t) => {
  t.mock.method(globalThis, 'fetch', async () =>
    Response.json({ detail: 'postgresql://private' }, { status: 503 }),
  )
  await assert.rejects(request('/syncs'), /временно недоступен/)
  t.mock.restoreAll()
  t.mock.method(globalThis, 'fetch', async () => {
    throw Error('private')
  })
  await assert.rejects(request('/syncs'), /Проверьте подключение/)
})
