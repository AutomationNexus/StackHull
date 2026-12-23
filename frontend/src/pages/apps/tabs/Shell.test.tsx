import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type { Schemas } from '../../../api/client'
import { AuthProvider } from '../../../auth/AuthContext'
import { res, sent, stubFetch } from '../../../test/helpers'
import { Shell } from './Shell'

const mocks = vi.hoisted(() => ({ terms: [] as FakeTerm[] }))
interface FakeTerm {
  rows: number
  cols: number
  open: ReturnType<typeof vi.fn>
  write: ReturnType<typeof vi.fn>
  dispose: ReturnType<typeof vi.fn>
  loadAddon: ReturnType<typeof vi.fn>
  feed: (d: string) => void
  keys: ((e: KeyboardEvent) => boolean) | null
  attachCustomKeyEventHandler: (f: (e: KeyboardEvent) => boolean) => void
  opts?: { theme?: Record<string, string>; fontFamily?: string }
}

vi.mock('@xterm/xterm', () => ({
  Terminal: class {
    rows = 24
    cols = 80
    open = vi.fn()
    write = vi.fn()
    dispose = vi.fn()
    loadAddon = vi.fn()
    cb: ((d: string) => void) | null = null
    onData = (f: (d: string) => void) => { this.cb = f }
    feed = (d: string) => this.cb?.(d)
    keys: ((e: KeyboardEvent) => boolean) | null = null
    attachCustomKeyEventHandler = (f: (e: KeyboardEvent) => boolean) => { this.keys = f }
    constructor(public opts?: Record<string, unknown>) { mocks.terms.push(this as unknown as FakeTerm) }
  },
}))
vi.mock('@xterm/addon-fit', () => ({ FitAddon: class { fit = vi.fn() } }))

class FakeSocket {
  static all: FakeSocket[] = []
  static OPEN = 1
  readyState = 0
  binaryType = ''
  sent: unknown[] = []
  onopen: (() => void) | null = null
  onmessage: ((e: { data: unknown }) => void) | null = null
  onclose: ((e: { code: number; reason: string }) => void) | null = null
  close = vi.fn()
  constructor(public url: string) { FakeSocket.all.push(this) }
  send(d: unknown) { this.sent.push(d) }
  accept() { this.readyState = 1; this.onopen?.() }
  hangUp(code: number, reason: string) { this.readyState = 3; this.onclose?.({ code, reason }) }
}
let resizeCb: (() => void) | null = null
const sock = () => FakeSocket.all[FakeSocket.all.length - 1]
const term = () => mocks.terms[mocks.terms.length - 1]

beforeEach(() => {
  document.cookie = 'hull_csrf=tok'
  FakeSocket.all = []
  mocks.terms.length = 0
  resizeCb = null
  vi.stubGlobal('WebSocket', FakeSocket)
  vi.stubGlobal('ResizeObserver', class {
    constructor(cb: () => void) { resizeCb = cb }
    observe() {}
    disconnect() {}
  })
})
afterEach(() => vi.unstubAllGlobals())

const app = {
  id: 'sonarr', name: 'Sonarr',
  containers: [{ name: 'hull-sonarr', state: 'running' }, { name: 'hull-sonarr-db', state: 'running' }],
} as Schemas['AppDetail']
const ticket = (over = {}) => res({ ticket: 'TEST-ticket-1', expires_in: 30, risky: false, risks: [], ...over })
const setup = { 'GET /api/auth/setup': res({ setup_required: false }), 'GET /api/auth/session': res({ username: 'admin' }) }
const show = () => render(<MemoryRouter><AuthProvider><Shell app={app} /></AuthProvider></MemoryRouter>)
const connect = async () => { await userEvent.click(await screen.findByRole('button', { name: 'Connect' })) }
const opened = async () => {
  const n = FakeSocket.all.length
  await connect()
  await waitFor(() => expect(FakeSocket.all).toHaveLength(n + 1))
  sock().accept()
}

test('the ticket goes in the first frame, never in the URL, on the page origin', async () => {
  const f = stubFetch({ ...setup, 'POST /api/apps/sonarr/exec/ticket': ticket() })
  show()
  await opened()
  expect(JSON.parse(sent(f, 'POST /api/apps/sonarr/exec/ticket')!.body as string)).toEqual({ container: 'main' })
  expect(sock().url).toBe(`ws://${window.location.host}/api/apps/sonarr/exec?container=main`)
  expect(sock().url).not.toContain('TEST-ticket-1')
  expect(sock().sent[0]).toBe('{"ticket":"TEST-ticket-1"}')
  expect(sock().binaryType).toBe('arraybuffer')
})

test('keystrokes go out as binary frames and received binary is written to the terminal', async () => {
  stubFetch({ ...setup, 'POST /api/apps/sonarr/exec/ticket': ticket() })
  show()
  await opened()
  term().feed('ls\r')
  const frame = sock().sent[sock().sent.length - 1] as Uint8Array
  expect(new TextDecoder().decode(frame)).toBe('ls\r')
  sock().onmessage?.({ data: new TextEncoder().encode('hello').buffer })
  expect(Array.from(term().write.mock.calls[0][0] as Uint8Array)).toEqual(Array.from(new TextEncoder().encode('hello')))
  expect(await screen.findByRole('timer')).toHaveTextContent('Idle timeout in 15:00')
})

// Keyboard focus must not be trapped in the terminal (WCAG 2.1.2): Tab leaves it, and Ctrl+I still sends a tab.
test('Tab leaves the terminal and Shift+Tab comes back out; Ctrl+I still types a tab, and the hint says so', async () => {
  stubFetch({ ...setup, 'POST /api/apps/sonarr/exec/ticket': ticket() })
  show()
  await opened()
  const key = (over: Partial<KeyboardEvent>) => ({ key: 'Tab', ctrlKey: false, shiftKey: false, altKey: false, metaKey: false, ...over }) as KeyboardEvent
  expect(term().keys).not.toBeNull()
  expect(term().keys?.(key({}))).toBe(false)
  expect(term().keys?.(key({ shiftKey: true }))).toBe(false)
  expect(term().keys?.(key({ ctrlKey: true }))).toBe(true)
  expect(await screen.findByText(/Press Ctrl\+I to send a Tab/)).toBeInTheDocument()
})

test('a resize frame follows the connect and a debounced container resize', async () => {
  stubFetch({ ...setup, 'POST /api/apps/sonarr/exec/ticket': ticket() })
  show()
  await opened()
  const size = JSON.stringify({ type: 'resize', rows: 24, cols: 80 })
  expect(sock().sent).toContain(size)
  term().rows = 30
  resizeCb?.()
  resizeCb?.()
  await waitFor(() => expect(sock().sent).toContain(JSON.stringify({ type: 'resize', rows: 30, cols: 80 })))
  expect(sock().sent.filter((x) => x === JSON.stringify({ type: 'resize', rows: 30, cols: 80 }))).toHaveLength(1)
})

test('a risky container warns by name and connects only after Open anyway', async () => {
  stubFetch({ ...setup, 'POST /api/apps/sonarr/exec/ticket': ticket({ risky: true, risks: ['privileged', 'docker_sock'] }) })
  show()
  await connect()
  expect(await screen.findByText(/privileged, docker_sock/)).toBeInTheDocument()
  expect(FakeSocket.all).toHaveLength(0)
  await userEvent.click(screen.getByRole('button', { name: 'Open anyway' }))
  expect(FakeSocket.all).toHaveLength(1)
  expect(sock().url).not.toContain('TEST-ticket-1')
})

test('a 403 reauth_required opens the ReauthDialog and the ticket is retried after it', async () => {
  let calls = 0
  const f = stubFetch({
    ...setup,
    'POST /api/auth/reauth': res({}, 200),
    'POST /api/apps/sonarr/exec/ticket': () => (++calls === 1 ? res({ code: 'reauth_required', message: 'confirm' }, 403) : ticket()),
  })
  show()
  await connect()
  expect(await screen.findByRole('heading', { name: 'Confirm your password' })).toBeInTheDocument()
  await userEvent.type(screen.getByLabelText('Password'), 'TEST-pw')
  await userEvent.click(screen.getByRole('button', { name: 'Confirm' }))
  await waitFor(() => expect(FakeSocket.all).toHaveLength(1))
  expect(f.mock.calls.filter((c) => c[0] === '/api/apps/sonarr/exec/ticket')).toHaveLength(2)
})

test('shell_disabled and an unknown container show their message and open nothing', async () => {
  stubFetch({ ...setup, 'POST /api/apps/sonarr/exec/ticket': res({ code: 'shell_disabled', message: 'shell access is off' }, 403) })
  show()
  await connect()
  expect(await screen.findByText('shell access is off')).toBeInTheDocument()
  expect(FakeSocket.all).toHaveLength(0)
  expect(screen.getByRole('button', { name: 'Connect' })).toBeInTheDocument()
})

test.each([
  [4001, 'idle', 'Closed after 15 minutes without input.'],
  [4002, 'max', 'Closed at the 60-minute session limit.'],
  [4003, 'disabled', 'Closed because shell access was turned off in Settings > Sign-in & security.'],
  [4004, 'logout', 'Closed because your login ended or expired.'],
  [1013, 'busy', 'Too many shells are open (limit 4). Close one and reconnect.'],
  [1008, 'ticket', 'The ticket was refused or had expired. Reconnect to get a new one.'],
  [1000, 'client', 'The shell ended.'],
  [1011, '', 'The shell failed, or the server shut down.'],
])('close %i %s is shown as its reason, with Reconnect and no automatic reconnect', async (code, reason, text) => {
  stubFetch({ ...setup, 'POST /api/apps/sonarr/exec/ticket': ticket() })
  show()
  await opened()
  sock().hangUp(code, reason)
  expect(await screen.findByText(text)).toBeInTheDocument()
  await new Promise((r) => setTimeout(r, 50))
  expect(FakeSocket.all).toHaveLength(1)
  expect(screen.getByRole('button', { name: 'Reconnect' })).toBeInTheDocument()
})

test('Reconnect asks for a new ticket and disposes the old terminal', async () => {
  const f = stubFetch({ ...setup, 'POST /api/apps/sonarr/exec/ticket': ticket() })
  show()
  await opened()
  const first = term()
  sock().hangUp(4001, 'idle')
  await userEvent.click(await screen.findByRole('button', { name: 'Reconnect' }))
  await waitFor(() => expect(FakeSocket.all).toHaveLength(2))
  expect(first.dispose).toHaveBeenCalled()
  expect(f.mock.calls.filter((c) => c[0] === '/api/apps/sonarr/exec/ticket')).toHaveLength(2)
})

test('the terminal is disposed and the socket closed on unmount and on a container change', async () => {
  stubFetch({ ...setup, 'POST /api/apps/sonarr/exec/ticket': ticket() })
  const { unmount } = show()
  await opened()
  const first = term()
  const firstSock = sock()
  await userEvent.selectOptions(screen.getByLabelText('Container'), 'db')
  expect(first.dispose).toHaveBeenCalledTimes(1)
  expect(firstSock.close).toHaveBeenCalled()
  expect(screen.getByRole('button', { name: 'Connect' })).toBeInTheDocument()
  await opened()
  const second = term()
  unmount()
  expect(second.dispose).toHaveBeenCalledTimes(1)
  expect(sock().close).toHaveBeenCalled()
  expect(sock().url).toContain('container=db')
})

test('a ticket that arrives after the tab is gone opens no terminal and no socket', async () => {
  let answer: (v: unknown) => void = () => {}
  // A reply held back until after the unmount (stubFetch awaits whatever the route returns).
  const held = (() => new Promise((r) => { answer = r })) as unknown as () => ReturnType<typeof res>
  const f = stubFetch({ ...setup, 'POST /api/apps/sonarr/exec/ticket': held })
  const view = show()
  await connect()
  await waitFor(() => expect(sent(f, 'POST /api/apps/sonarr/exec/ticket')).toBeTruthy())
  view.unmount()
  answer(ticket())
  await new Promise((r) => setTimeout(r, 0))
  expect(FakeSocket.all).toHaveLength(0)
  expect(mocks.terms).toHaveLength(0)
})

test('the terminal takes its colours and font from the design tokens, leaving unset ones to xterm', async () => {
  const root = document.documentElement.style
  root.setProperty('--bg-log', '#0b1020')
  root.setProperty('--fg-log', '#d8e0f0')
  root.setProperty('--font-mono', 'monospace')
  try {
    stubFetch({ ...setup, 'POST /api/apps/sonarr/exec/ticket': ticket() })
    show()
    await opened()
    await waitFor(() => expect(term()).toBeDefined())
    expect(term().opts?.theme).toEqual({ background: '#0b1020', foreground: '#d8e0f0' })
    expect(term().opts?.fontFamily).toBe('monospace')
    expect(screen.getByLabelText('Shell of main')).toHaveClass('term-frame')
  } finally {
    for (const v of ['--bg-log', '--fg-log', '--font-mono']) root.removeProperty(v)
  }
})
