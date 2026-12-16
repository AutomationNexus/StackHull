import { act } from '@testing-library/react'
import { vi } from 'vitest'
import { QUIET_ATTENTION } from './attention'

export function res(body: unknown, status = 200, headers: Record<string, string> = {}) {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: { get: (k: string) => headers[k] ?? null },
    json: async () => body,
    text: async () => (typeof body === 'string' ? body : JSON.stringify(body)),
  }
}

type Reply = ReturnType<typeof res>
type Route = Reply | ((init: RequestInit) => Reply)

/** Stub `fetch`: routes are keyed `"METHOD /path"`; anything else answers 404. The shell-wide attention poller
    asks for `/api/system/attention` wherever `renderAt` mounts it, so a quiet answer is there unless a test sets its own. */
export function stubFetch(routes: Record<string, Route>) {
  const all: Record<string, Route> = { 'GET /api/system/attention': res(QUIET_ATTENTION), ...routes }
  const fn = vi.fn(async (path: string, init: RequestInit = {}) => {
    const r = all[`${init.method ?? 'GET'} ${path}`]
    if (!r) return res({ code: 'not_found', message: 'nope' }, 404)
    return typeof r === 'function' ? r(init) : r
  })
  vi.stubGlobal('fetch', fn)
  return fn
}

export const sent = (fn: ReturnType<typeof stubFetch>, key: string) => {
  const [method, path] = key.split(' ')
  const call = fn.mock.calls.find((c) => c[0] === path && (c[1]?.method ?? 'GET') === method)
  return call?.[1] as (RequestInit & { headers: Record<string, string> }) | undefined
}

/** How many requests matching `"METHOD /path"` the stub has received. */
export const sentCount = (fn: ReturnType<typeof stubFetch>, key: string) => {
  const [method, path] = key.split(' ')
  return fn.mock.calls.filter((c) => c[0] === path && (c[1]?.method ?? 'GET') === method).length
}

/** A route that stays unanswered until the test calls `answer`, for what a control shows while its request is in
    flight. `stubFetch` awaits whatever a route returns, so handing it a pending promise holds that one request open. */
export function held(reply: Reply = res({})) {
  const waiting: ((r: Reply) => void)[] = []
  const route = (() => new Promise<Reply>((resolve) => { waiting.push(resolve) })) as unknown as Route
  return { route, answer: (r: Reply = reply) => act(async () => { waiting.splice(0).forEach((resolve) => resolve(r)) }) }
}

export class FakeEventSource {
  static instances: FakeEventSource[] = []
  static CLOSED = 2
  readyState = 1
  onmessage: ((e: MessageEvent<string>) => void) | null = null
  onerror: (() => void) | null = null
  close = vi.fn(() => {
    this.readyState = 2
  })
  constructor(public url: string) {
    FakeEventSource.instances.push(this)
  }
  emit(payload: unknown) {
    this.onmessage?.({ data: JSON.stringify(payload) } as MessageEvent<string>)
  }
}

export function stubEventSource() {
  FakeEventSource.instances = []
  vi.stubGlobal('EventSource', FakeEventSource)
  return FakeEventSource
}

/** Queue animation frames instead of running them, so a test decides when a batch flushes. */
export function stubFrames() {
  const frames: ((t: number) => void)[] = []
  vi.stubGlobal('requestAnimationFrame', (cb: (t: number) => void) => {
    frames.push(cb)
    return frames.length
  })
  vi.stubGlobal('cancelAnimationFrame', (id: number) => { frames[id - 1] = () => undefined })
  const run = () => act(() => { for (const cb of frames.splice(0)) cb(0) })
  return { run, pending: () => frames.length }
}
