/* The hero and the cards under it, on the shell's own attention answer: every test states its
   `/api/system/attention` reply and drives the clock itself. */
import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type { Schemas } from '../../api/client'
import { useAttention, type AttentionState } from '../../hooks/useAttention'
import { attentionDoc, attentionItem, manyItems, QUIET_ATTENTION } from '../../test/attention'
import { held, res, sent, stubFetch } from '../../test/helpers'
import { renderAt } from '../../test/render'
import { Hero } from './Hero'
import { NeedsYou } from './NeedsYou'
import type { Query } from './query'

const URL = 'GET /api/system/attention'
const FAILURE = { code: 'internal', message: 'The attention check failed', detail: { error_id: 'abcdef123456' } }
const WARNING = 'Could not refresh: The attention check failed (Error id: abcdef123456)'

const q = <T,>(data?: T, error?: string): Query<T> => ({ data, error, reload: () => undefined })
type Row = Partial<Schemas['AppSummary']>
const list = (...rows: Row[]) =>
  q({ apps: rows.map((r, i) => ({ id: `a${i}`, name: `App ${i}`, installed: true, state: 'running', unhealthy: false, has_icon: false, ...r })) } as unknown as Schemas['AppList'])
const offers = (...rows: Record<string, unknown>[]) =>
  q(rows.map((r) => ({ profile: 'safe', available_tag: null, available_digest: null, held_digest: null, held_tag: null, ...r })) as unknown as Schemas['UpdateOut'][])
const certs = (...rows: Record<string, unknown>[]) =>
  q(rows.map((r) => ({ name: 'example.com', status: 'active', days_left: 60, last_error: null, ...r })) as unknown as Schemas['CertOut'][])

type Props = Omit<Parameters<typeof Hero>[0], 'attention'>
const props = (over: Partial<Props> = {}): Props => ({
  apps: list({}, {}), updates: offers(), certs: certs({}), backups: q<Schemas['BackupOut'][]>([]), hostName: 'hullbox', uptimeSeconds: 86_400 * 3, ...over,
})
const QUIET: AttentionState = {
  items: [], counts: { critical: 0, warning: 0, info: 0 }, generatedAt: '2026-01-01T12:00:00Z', loading: false, error: undefined,
  errorId: null, refreshing: false, reload: () => undefined, urgent: [], badge: 0,
}
const hero = (over: Partial<Props> = {}) => {
  render(<MemoryRouter><Hero attention={QUIET} {...props(over)} /></MemoryRouter>)
  return screen.getByRole('region', { name: 'Server status' })
}
/** The figure under a fact's label. */
const fact = (name: string) => screen.getByRole('link', { name }).closest('div')!.querySelector('dd')!

/** Let the fetch, json and state updates of one request settle inside act. */
async function flush() {
  await act(async () => {
    for (let i = 0; i < 8; i++) await Promise.resolve()
  })
}
function Block(p: Props) {
  const attention = useAttention()
  return <><Hero attention={attention} {...p} /><NeedsYou attention={attention} names={new Map()} /></>
}
async function mount(over: Partial<Props> = {}) {
  renderAt(<Block {...props(over)} />, '/')
  await flush()
  return screen.getByRole('region', { name: 'Server status' })
}
const cards = () => within(screen.getByRole('list', { name: 'Needs you' })).getAllByRole('listitem')
async function comeBack() {
  act(() => { fireEvent.focus(window) }) // coming back to the tab reloads once after a short debounce
  await act(async () => { vi.advanceTimersByTime(1000) })
  await flush()
}

beforeEach(() => vi.useFakeTimers({ now: new Date('2026-01-02T12:00:00Z') }))
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

test('nothing urgent and every app up: "Everything is running", and no cards', async () => {
  stubFetch({ [URL]: res(QUIET_ATTENTION) })
  const region = await mount()
  expect(within(region).getByRole('heading', { level: 2, name: 'Everything is running' })).toBeInTheDocument()
  expect(region).toHaveAccessibleDescription('Everything is running')
  expect(region).toHaveTextContent('All 2 apps are running.')
  expect(region).toHaveTextContent('hullbox, up 3 days')
  expect(screen.queryByRole('list', { name: 'Needs you' })).toBeNull()
  expect(region).toHaveAttribute('data-state', 'quiet')
  expect(region).not.toHaveAttribute('aria-busy')
})

test.each([[2, '2 notes'], [1, '1 note']])('%i info items keep the quiet sentence and link to the page', async (n, name) => {
  stubFetch({ [URL]: res(attentionDoc(manyItems(n, 'info'))) })
  const region = await mount()
  expect(region).toHaveTextContent('Everything is running')
  expect(within(region).getByRole('link', { name })).toHaveAttribute('href', '/attention')
  expect(screen.queryByRole('list', { name: 'Needs you' })).toBeNull()
})

test('while the check is on its way the hero is busy and claims nothing', async () => {
  vi.stubGlobal('fetch', vi.fn(() => new Promise(() => undefined)))
  const region = await mount()
  expect(region).toHaveAttribute('aria-busy', 'true')
  expect(region).toHaveAttribute('data-state', 'loading')
  expect(within(region).getByRole('heading', { name: 'Checking your server' })).toBeInTheDocument()
  expect(region).not.toHaveTextContent('Everything is running')
})

test('a quiet answer without the app list is still checking; a failed app list says so', () => {
  const { unmount } = render(<MemoryRouter><Hero attention={QUIET} {...props({ apps: q<Schemas['AppList']>() })} /></MemoryRouter>)
  expect(screen.getByRole('region', { name: 'Server status' })).toHaveAttribute('aria-busy', 'true')
  expect(screen.getByRole('heading', { name: 'Checking your server' })).toBeInTheDocument()
  unmount()
  const region = hero({ apps: q<Schemas['AppList']>(undefined, 'apps down') })
  expect(region).not.toHaveAttribute('aria-busy')
  expect(region).toHaveTextContent('Could not read your apps')
  expect(fact('Apps running')).toHaveTextContent('—') // never a zero
})

test('urgent items: the count in the sentence and one card each, critical first; notes stay on the page', async () => {
  stubFetch({
    [URL]: res(attentionDoc([
      attentionItem({ id: 'c', severity: 'critical', title: 'Data disk is almost full' }),
      attentionItem({ id: 'w', severity: 'warning', title: 'Backups need attention' }),
      attentionItem({ id: 'i', severity: 'info', title: 'App updates available' }),
    ])),
  })
  const region = await mount()
  expect(within(region).getByRole('heading', { name: '2 things need you' })).toBeInTheDocument()
  expect(region).toHaveAttribute('data-state', 'urgent')
  expect(cards().map((c) => c.textContent)).toEqual([
    expect.stringContaining('Data disk is almost full'), expect.stringContaining('Backups need attention')])
  expect(screen.queryByText('App updates available')).toBeNull()
  expect(within(region).getByRole('link', { name: '1 note' })).toHaveAttribute('href', '/attention')
})

test('more than four urgent items show four cards and a link to the whole list', async () => {
  stubFetch({ [URL]: res(attentionDoc([...manyItems(7), ...manyItems(2, 'info')])) })
  const region = await mount()
  expect(region).toHaveTextContent('7 things need you')
  expect(cards()).toHaveLength(4)
  expect(screen.queryByText('warning item 5')).toBeNull()
  expect(within(region).getByRole('link', { name: 'Show all (9)' })).toHaveAttribute('href', '/attention')
})

test('four urgent items need no show-all link', async () => {
  stubFetch({ [URL]: res(attentionDoc(manyItems(4))) })
  await mount()
  expect(cards()).toHaveLength(4)
  expect(screen.queryByRole('link', { name: /Show all/ })).toBeNull()
})

test('a failed refresh keeps the old cards and warns beside them; a later answer clears the warning', async () => {
  let n = 0
  stubFetch({ [URL]: () => (n++ === 1 ? res(FAILURE, 500) : res(attentionDoc(manyItems(2)))) })
  await mount()
  await comeBack()
  expect(cards()).toHaveLength(2) // never blanked
  expect(screen.getByRole('status')).toHaveTextContent(WARNING)
  expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull()
  await comeBack()
  expect(screen.queryByRole('status')).toBeNull()
  expect(cards()).toHaveLength(2)
})

// a failed refresh after an EMPTY answer is a failed refresh, not a failed first load.
test('a failed refresh after a quiet answer keeps the sentence and warns beside it, with no Retry', async () => {
  let n = 0
  stubFetch({ [URL]: () => (n++ === 0 ? res(attentionDoc(manyItems(2, 'info'))) : res(FAILURE, 500)) })
  const region = await mount()
  await comeBack()
  expect(region).toHaveAttribute('data-state', 'quiet')
  expect(within(region).getByRole('link', { name: '2 notes' })).toBeInTheDocument()
  expect(screen.getByRole('status')).toHaveTextContent(WARNING)
  expect(screen.queryByRole('alert')).toBeNull()
  expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull()
})

test('a failed first check shows the message and Retry, never "all good"; Retry is busy until its answer lands', async () => {
  const second = held(res(attentionDoc(manyItems(1))))
  let n = 0
  stubFetch({ [URL]: (init) => (n++ === 0 ? res(FAILURE, 500) : (second.route as (i: RequestInit) => ReturnType<typeof res>)(init)) })
  const region = await mount()
  expect(region).toHaveAttribute('data-state', 'error')
  expect(within(region).getByRole('alert')).toHaveTextContent('The attention check failed (Error id: abcdef123456)')
  expect(region).toHaveTextContent('Could not check your server')
  expect(region).not.toHaveTextContent('All good')

  fireEvent.click(within(region).getByRole('button', { name: 'Retry' }))
  await flush()
  expect(n).toBe(2)
  const retry = within(region).getByRole('button', { name: 'Retry' })
  expect(retry).toBeDisabled()
  expect(retry).toHaveAttribute('aria-busy', 'true')
  await second.answer()
  await flush()
  expect(cards()).toHaveLength(1)
  expect(within(region).queryByRole('alert')).toBeNull()
  expect(within(region).queryByRole('button', { name: 'Retry' })).toBeNull()
})

test('the four facts are words, each label a link to the page that answers it', () => {
  const region = hero({
    apps: list({}, {}, { state: 'stopped' }, { state: 'partial' }),
    updates: offers({ app: 'a', available_digest: 'sha256:a', held_digest: 'sha256:b' }, { app: 'b' }, { app: 'c', available_digest: 'same', held_digest: 'same' }),
    certs: certs({ days_left: 1 }),
    backups: q([
      { id: 'old', status: 'ok', started_at: '2026-01-01T00:00:00Z', finished_at: '2026-01-01T00:10:00Z' },
      { id: 'new', status: 'ok', started_at: '2026-01-02T03:00:00Z', finished_at: '2026-01-02T03:05:00Z' },
    ] as unknown as Schemas['BackupOut'][]),
  })
  expect(fact('Apps running')).toHaveTextContent('2 of 4')
  expect(region).toHaveTextContent('2 of 4 apps are running: 1 stopped, 1 not healthy.')
  expect(fact('Last backup')).toHaveTextContent('8 h ago')
  expect(fact('Last backup')!.querySelector('time')).toHaveAttribute('datetime', expect.stringContaining('2026-01-02T03:05'))
  expect(fact('Certificate')).toHaveTextContent('1 day left')
  expect(fact('Certificate')).toHaveAttribute('title', 'example.com: active')
  expect(fact('Updates')).toHaveTextContent('1 available')
  const to = (name: string) => screen.getByRole('link', { name }).getAttribute('href')
  expect(['Apps running', 'Last backup', 'Certificate', 'Updates', 'Add an app'].map(to))
    .toEqual(['/apps', '/settings/backups', '/settings/certificates', '/settings/updates', '/store'])
})

test('a failed read is an em dash, an unanswered one three dots, an empty one a word', () => {
  const { unmount } = render(<MemoryRouter><Hero attention={QUIET} {...props({
    updates: q<Schemas['UpdateOut'][]>(undefined, 'down'), certs: q<Schemas['CertOut'][]>(undefined, 'down'), backups: q<Schemas['BackupOut'][]>(undefined, 'down'),
  })} /></MemoryRouter>)
  for (const n of ['Last backup', 'Certificate', 'Updates']) expect(fact(n)).toHaveTextContent('—')
  unmount()
  const second = render(<MemoryRouter><Hero attention={QUIET} {...props({ updates: q<Schemas['UpdateOut'][]>(), certs: q<Schemas['CertOut'][]>(), backups: q<Schemas['BackupOut'][]>() })} /></MemoryRouter>)
  for (const n of ['Last backup', 'Certificate', 'Updates']) expect(fact(n)).toHaveTextContent('…')
  second.unmount()
  hero({ certs: certs(), updates: offers() })
  expect(fact('Last backup')).toHaveTextContent('None yet')
  expect(fact('Certificate')).toHaveTextContent('None yet')
  expect(fact('Updates')).toHaveTextContent('0 available')
})

test('a certificate that failed or has no expiry reads as itself', () => {
  const { unmount } = render(<MemoryRouter><Hero attention={QUIET} {...props({ certs: certs({ days_left: null }) })} /></MemoryRouter>)
  expect(fact('Certificate')).toHaveTextContent('No expiry known')
  unmount()
  hero({ certs: certs({ status: 'failed', days_left: 40 }) })
  expect(fact('Certificate')).toHaveTextContent('Failed')
})

test.each([
  ['a version offer counts, alone or beside a digest offer', [{ app: 'a', available_tag: 'v2' }, { app: 'b', available_tag: 'v1', available_digest: 'x' }, { app: 'c' }], '2 available'],
  ['two containers of one app count once', [{ app: 'bd', available_tag: 'v2' }, { app: 'bd', available_tag: 'v2' }], '1 available'],
  ['a manual-profile offer does not count', [{ app: 'a', profile: 'manual', available_tag: 'v2' }], '0 available'],
  ['a rolled-back digest does not count', [{ app: 'a', available_digest: 'same', held_digest: 'same' }], '0 available'],
])('updates: %s', (_, rows, text) => {
  hero({ updates: offers(...rows) })
  expect(fact('Updates')).toHaveTextContent(text)
})

test('"Back up now" queues one backup and links to its job; a refusal is an alert', async () => {
  let ok = true
  const f = stubFetch({ 'POST /api/backups/run': () => (ok ? res({ job_id: 42 }, 202) : res({ code: 'conflict', message: 'A backup is running' }, 409)) })
  hero()
  fireEvent.click(screen.getByRole('button', { name: 'Back up now' }))
  await flush()
  expect(JSON.parse(String(sent(f, 'POST /api/backups/run')?.body))).toEqual({})
  expect(screen.getByRole('status')).toHaveTextContent('Backup queued.')
  expect(screen.getByRole('link', { name: 'Follow job 42' })).toHaveAttribute('href', '/jobs/42')
  ok = false
  fireEvent.click(screen.getByRole('button', { name: 'Back up now' }))
  await flush()
  expect(screen.getByRole('alert')).toHaveTextContent('A backup is running')
  expect(screen.queryByRole('link', { name: 'Follow job 42' })).toBeNull() // the old answer is gone
})

test('after a failed refresh the last figures are marked as such, and the sentence does not say that all is well', () => {
  const region = hero({
    apps: { ...list({}, {}), error: 'apps down' }, updates: { ...offers({ app: 'a', available_tag: '2' }), error: 'updates down' },
    certs: { ...certs({}), error: 'certs down' },
  })
  expect(within(region).getByRole('heading', { name: 'Could not refresh your apps' })).toBeInTheDocument()
  expect(region).not.toHaveTextContent('Everything is running')
  expect(region).not.toHaveTextContent('All good')
  expect(region).toHaveTextContent('Last known: All 2 apps are running.')
  const note = (name: string) => fact(name).parentElement
  for (const name of ['Apps running', 'Certificate', 'Updates']) expect(note(name)).toHaveTextContent('Last known, could not refresh')
  expect(fact('Updates')).toHaveTextContent('1 available')
  expect(note('Last backup')).not.toHaveTextContent('Last known') // its own read was fine
})

test.each([['failed', 'Failed', 'fail'], ['partial', 'Partial', 'warn']])('a last backup that is %s says so beside its time', (status, word, tone) => {
  const set = { id: 's', status, started_at: '2026-01-02T09:00:00Z', finished_at: '2026-01-02T10:00:00Z' }
  hero({ backups: q([set] as unknown as Schemas['BackupOut'][]) })
  expect(fact('Last backup')).toHaveTextContent(word)
  expect(fact('Last backup').querySelector(`[data-tone="${tone}"]`)).not.toBeNull()
  expect(fact('Last backup').parentElement!.querySelector('time')).toHaveAttribute('datetime', '2026-01-02T10:00:00Z')
})
