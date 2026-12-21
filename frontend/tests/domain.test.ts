import assert from 'node:assert/strict'
import { test } from 'node:test'
import { changesQuery, githubUrl, invalidCredentials, isActive, isUUID } from '../src/domain.ts'
import { ApiError, request } from '../src/api.ts'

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
