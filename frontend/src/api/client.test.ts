import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { stubFetch, res, sent, sentCount } from '../test/helpers'
import { ApiError, api, configureClient, describeError, errorIdOf, fieldMessage, loginUrl, post, safeNext } from './client'

const onUnauthorized = vi.fn()
const requestReauth = vi.fn()

beforeEach(() => {
  document.cookie = 'hull_csrf=tok1'
  configureClient({ onUnauthorized, requestReauth })
})
afterEach(() => {
  vi.unstubAllGlobals()
  vi.clearAllMocks()
  document.cookie = 'hull_csrf=; expires=Thu, 01 Jan 1970 00:00:00 GMT'
})

test.each(['POST', 'PUT', 'PATCH', 'DELETE'] as const)('%s sends the current CSRF cookie', async (method) => {
  const f = stubFetch({ [`${method} /api/x`]: res({ ok: 1 }) })
  await api('/api/x', { method, body: { a: 1 } })
  expect(sent(f, `${method} /api/x`)?.headers['X-CSRF-Token']).toBe('tok1')
  document.cookie = 'hull_csrf=tok2'
  await api('/api/x', { method })
  expect(f.mock.calls[1][1]?.headers).toMatchObject({ 'X-CSRF-Token': 'tok2' })
})

test('a call refused again after the cookie was renewed is an error, not a loop', async () => {
  const f = stubFetch({
    'POST /api/x': res({ code: 'csrf_failed', message: 'CSRF check failed' }, 403),
    'GET /api/auth/session': res({ username: 'admin' }),
  })
  await expect(post('/api/x')).rejects.toMatchObject({ status: 403, code: 'csrf_failed' })
  expect(sentCount(f, 'POST /api/x')).toBe(2)
})

test('GET sends no CSRF header and uses the same-origin cookie jar', async () => {
  const f = stubFetch({ 'GET /api/x': res({}) })
  await api('/api/x')
  expect(sent(f, 'GET /api/x')?.headers).not.toHaveProperty('X-CSRF-Token')
  expect(sent(f, 'GET /api/x')?.credentials).toBe('same-origin')
})

test('a missing cookie refreshes the session once before sending', async () => {
  document.cookie = 'hull_csrf=; expires=Thu, 01 Jan 1970 00:00:00 GMT'
  const f = stubFetch({
    'GET /api/auth/session': () => {
      document.cookie = 'hull_csrf=fresh'
      return res({ username: 'a', reauth_valid_until: null })
    },
    'POST /api/x': res({}),
  })
  await post('/api/x')
  expect(f.mock.calls.map((c) => c[0])).toEqual(['/api/auth/session', '/api/x'])
  expect(sent(f, 'POST /api/x')?.headers['X-CSRF-Token']).toBe('fresh')
})

test('401 signals the login page; the error is still thrown', async () => {
  stubFetch({ 'GET /api/x': res({ code: 'unauthorized', message: 'no' }, 401) })
  await expect(api('/api/x')).rejects.toMatchObject({ status: 401, code: 'unauthorized' })
  expect(onUnauthorized).toHaveBeenCalledOnce()
})

test('inline and public modes leave 401 to the caller', async () => {
  stubFetch({ 'POST /api/auth/login': res({ code: 'unauthorized', message: 'bad' }, 401) })
  await expect(post('/api/auth/login', {}, 'public')).rejects.toBeInstanceOf(ApiError)
  expect(onUnauthorized).not.toHaveBeenCalled()
})

test('next is an in-app path only', () => {
  expect(safeNext('/apps/x?y=1')).toBe('/apps/x?y=1')
  for (const bad of ['//evil', 'https://evil.example', '/\\evil', '/a//b', '/\t/evil', '', null]) {
    expect(safeNext(bad)).toBe('/')
  }
  expect(loginUrl('//evil')).toBe('/login?next=%2F')
  expect(loginUrl('/store')).toBe('/login?next=%2Fstore')
  // the setting an address points at survives; one that could not pass the check costs only itself
  expect(loginUrl('/settings/general', '#timezone')).toBe('/login?next=%2Fsettings%2Fgeneral%23timezone')
  expect(loginUrl('/store?q=1', '#a//b')).toBe('/login?next=%2Fstore%3Fq%3D1')
  expect(loginUrl('//evil', '#x')).toBe('/login?next=%2F')
})

test('reauth_required opens the dialog and retries exactly once', async () => {
  requestReauth.mockResolvedValue(true)
  const f = stubFetch({
    'POST /api/x': res({ code: 'reauth_required', message: 'again' }, 403),
  })
  await expect(post('/api/x')).rejects.toMatchObject({ code: 'reauth_required' })
  expect(requestReauth).toHaveBeenCalledOnce()
  expect(f.mock.calls.filter((c) => c[0] === '/api/x')).toHaveLength(2)
})

test('after reauth the retry succeeds', async () => {
  requestReauth.mockResolvedValue(true)
  let n = 0
  stubFetch({ 'POST /api/x': () => (n++ ? res({ done: true }) : res({ code: 'reauth_required', message: '' }, 403)) })
  await expect(post('/api/x')).resolves.toEqual({ done: true })
})

test('a late reauth refusal is retried when the session window is already open', async () => {
  let n = 0
  const f = stubFetch({
    'GET /api/auth/session': res({ username: 'admin', reauth_valid_until: new Date(Date.now() + 60_000).toISOString() }),
    'POST /api/x': () => (n++ ? res({ done: true }) : res({ code: 'reauth_required', message: 'again' }, 403)),
  })
  // the call was sent before the window was refreshed, so its refusal owes a retry, not a second prompt
  await expect(post('/api/x')).resolves.toEqual({ done: true })
  expect(requestReauth).not.toHaveBeenCalled()
  expect(f.mock.calls.filter((c) => c[0] === '/api/x')).toHaveLength(2)
})

test('an expired reauth window still opens the dialog', async () => {
  requestReauth.mockResolvedValue(true)
  let n = 0
  stubFetch({
    'GET /api/auth/session': res({ username: 'admin', reauth_valid_until: new Date(Date.now() - 60_000).toISOString() }),
    'POST /api/x': () => (n++ ? res({ done: true }) : res({ code: 'reauth_required', message: '' }, 403)),
  })
  await expect(post('/api/x')).resolves.toEqual({ done: true })
  expect(requestReauth).toHaveBeenCalledOnce()
})

test('Cancel rejects with reauth_cancelled and does not retry', async () => {
  requestReauth.mockResolvedValue(false)
  const f = stubFetch({ 'POST /api/x': res({ code: 'reauth_required', message: '' }, 403) })
  await expect(post('/api/x')).rejects.toMatchObject({ code: 'reauth_cancelled' })
  expect(f.mock.calls.filter((c) => c[0] === '/api/x')).toHaveLength(1)
})

test('errors carry status, code, message and Retry-After', async () => {
  stubFetch({ 'POST /api/x': res({ code: 'rate_limited', message: 'slow' }, 429, { 'Retry-After': '120' }) })
  await expect(post('/api/x', undefined, 'public')).rejects.toMatchObject({
    status: 429, code: 'rate_limited', message: 'slow', retryAfter: 120,
  })
})

test('errorIdOf reads only a plain-hex id from an ApiError detail', () => {
  expect(errorIdOf(new ApiError(500, 'internal', 'boom', { error_id: 'abcdef123456' }))).toBe('abcdef123456')
  expect(errorIdOf(new ApiError(500, 'internal', 'boom', { error_id: '<b>x</b>' }))).toBeNull()
  expect(errorIdOf(new ApiError(500, 'internal', 'boom', { error_id: 42 }))).toBeNull()
  expect(errorIdOf(new ApiError(500, 'internal', 'boom', { error_id: 'abc' }))).toBeNull()
  expect(errorIdOf(new ApiError(500, 'internal', 'boom'))).toBeNull()
  expect(errorIdOf(new Error('x'))).toBeNull()
})

test('describeError shows the id beside the message, and never invents one', () => {
  expect(describeError(new ApiError(500, 'internal', 'boom', { error_id: 'abcdef123456' })))
    .toBe('boom (Error id: abcdef123456)')
  expect(describeError(new ApiError(400, 'invalid', 'bad input'))).toBe('bad input')
  expect(describeError(new Error('socket closed'))).toBe('Request failed')
})

test('the signal reaches fetch', async () => {
  const f = stubFetch({ 'GET /api/x': res({}) })
  const controller = new AbortController()
  await api('/api/x', { signal: controller.signal })
  expect(sent(f, 'GET /api/x')?.signal).toBe(controller.signal)
})

test('fieldMessage reads the 422 entry whose path names the field, and a list item counts for its list', () => {
  const e = new ApiError(422, 'validation_error', 'invalid', { errors: [
    { loc: ['body', 'puid'], msg: 'must be at least 1', type: 'value_error' },
    { loc: ['body', 'ipam_exclude', '0'], msg: 'not a CIDR range', type: 'value_error' },
  ] })
  expect(fieldMessage(e, 'puid')).toBe('must be at least 1')
  expect(fieldMessage(e, 'ipam_exclude')).toBe('not a CIDR range')
  expect(fieldMessage(e, 'pgid')).toBeUndefined()
})

test('fieldMessage is undefined for anything that carries no error list', () => {
  expect(fieldMessage(new ApiError(500, 'internal', 'boom'), 'puid')).toBeUndefined()
  expect(fieldMessage(new ApiError(422, 'validation_error', 'bad', { errors: 'nope' }), 'puid')).toBeUndefined()
  expect(fieldMessage(new ApiError(422, 'validation_error', 'bad', { errors: [{ msg: 'x' }, null] }), 'puid')).toBeUndefined()
  expect(fieldMessage(new Error('socket closed'), 'puid')).toBeUndefined()
  expect(fieldMessage(null, 'puid')).toBeUndefined()
})

test('an aborted request is not wrapped and never redirects to login', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => {
    throw new DOMException('The operation was aborted.', 'AbortError')
  }))
  const err: unknown = await api('/api/x').catch((e: unknown) => e)
  expect(err).not.toBeInstanceOf(ApiError)
  expect((err as Error).name).toBe('AbortError')
  expect(onUnauthorized).not.toHaveBeenCalled()
})
