import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type { Schemas } from '../../api/client'
import { res, stubFetch } from '../../test/helpers'
import { HOST_STATS_INTERVAL_MS as POLL_MS } from '../../hooks/useHostStats'
import { Stats } from './Stats'

beforeEach(() => vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] }))
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

const GiB = 1024 ** 3
const host: Schemas['HostOut'] = {
  available: true, cpu_count: 4, cpu_percent: 12.5, uptime_seconds: 90000, load: { one: 0.5, five: 0.4, fifteen: 0.3 },
  memory: { total: 8 * GiB, available: 6 * GiB, used: 2 * GiB, percent: 25 },
  disks: [{ name: 'data', path: '/srv/data', total: 100 * GiB, used: 40 * GiB, free: 60 * GiB, percent: 40 }],
}
const row = (over: Partial<Schemas['ContainerStats']> = {}): Schemas['ContainerStats'] => ({
  name: 'hull-sonarr', app: 'sonarr', cpu_percent: 3.2, memory_used: 512 * 1024 ** 2, memory_limit: GiB, memory_percent: 50,
  net_rx_bytes: 2048, net_tx_bytes: 1024, block_read_bytes: 0, block_write_bytes: 4096, ...over,
})
const view = () => render(<MemoryRouter><Stats /></MemoryRouter>)
const flush = () => act(async () => { await vi.advanceTimersByTimeAsync(0) })

const HKEY = 'GET /api/system/stats/history?range=1h'
const history = (over: Partial<Schemas['StatsHistory']> = {}): Schemas['StatsHistory'] => ({
  range: '1h', generated_at: '2026-11-24T12:00:00Z',
  host: [
    { at: 1_700_000_000, cpu_percent: 10, mem_percent: 40, mem_used: GiB, mem_total: 8 * GiB },
    { at: 1_700_000_060, cpu_percent: 30, mem_percent: 50, mem_used: 4 * GiB, mem_total: 8 * GiB },
  ],
  ...over,
})

test('renders the host figures and a row per container', async () => {
  stubFetch({ 'GET /api/system/stats': res({ host, containers: [row()], age_seconds: 2 }), [HKEY]: res(history()) })
  view()
  await flush()
  expect(screen.getByText('12.5%')).toBeInTheDocument()
  expect(screen.getByText('of 4 cores')).toBeInTheDocument()
  expect(screen.getByRole('meter', { name: 'CPU use' })).toHaveAttribute('aria-valuenow', '12.5')
  expect(screen.getByRole('meter', { name: 'Memory use' })).toHaveAttribute('aria-valuenow', '25')
  expect(screen.getByText(/2\.0 GiB of 8\.0 GiB/)).toBeInTheDocument()
  expect(screen.getByText('0.5 / 0.4 / 0.3')).toBeInTheDocument()
  expect(screen.getByText('1d 1h')).toBeInTheDocument()
  expect(screen.getByRole('row', { name: /data/ })).toHaveTextContent('40.0 GiB of 100.0 GiB')
  const r = within(screen.getByRole('row', { name: /hull-sonarr/ }))
  expect(r.getByRole('link', { name: 'hull-sonarr' })).toHaveAttribute('href', '/apps/sonarr')
  expect(r.getByText('3.2%')).toBeInTheDocument()
  expect(r.getByText('2.0 KiB / 1.0 KiB')).toBeInTheDocument()
})

test('available false says so and shows no zeros', async () => {
  const off = { available: false, cpu_count: null, cpu_percent: null, uptime_seconds: null, load: null, memory: null, disks: [] }
  stubFetch({ 'GET /api/system/stats': res({ host: off, containers: [], age_seconds: null }),
    [HKEY]: res({ range: '1h', generated_at: '2026-11-24T12:00:00Z', host: [] }) })
  view()
  await flush()
  expect(screen.getByRole('status')).toHaveTextContent('Host figures are not available')
  expect(screen.queryByText('Host')).not.toBeInTheDocument()
  expect(screen.queryByText(/%/)).not.toBeInTheDocument()
  expect(screen.getByText('Waiting for the first sample...')).toBeInTheDocument()
})

test('polls one request at a time and stops on unmount', async () => {
  let release: (() => void) | undefined
  let calls = 0
  const f = stubFetch({})
  f.mockImplementation(async (path: string) => {
    if (path !== '/api/system/stats') return res({ range: '1h', generated_at: '2026-11-24T12:00:00Z', host: [] })
    calls += 1
    if (calls === 2) await new Promise<void>((r) => { release = r })
    return res({ host, containers: [], age_seconds: 1 })
  })
  const { unmount } = view()
  await flush()
  const polls = () => f.mock.calls.filter(([path]) => path === '/api/system/stats').length
  expect(polls()).toBe(1)
  await act(async () => { await vi.advanceTimersByTimeAsync(POLL_MS) })
  expect(polls()).toBe(2) // held open
  await act(async () => { await vi.advanceTimersByTimeAsync(POLL_MS * 3) })
  expect(polls()).toBe(2) // no overlapping request while the answer is pending
  unmount()
  await act(async () => { release?.(); await vi.advanceTimersByTimeAsync(POLL_MS * 5) })
  expect(polls()).toBe(2) // stopped: nothing is scheduled after unmount
})

test('an API error is shown', async () => {
  stubFetch({ 'GET /api/system/stats': res({ code: 'internal', message: 'stats broke' }, 500),
    [HKEY]: res({ range: '1h', generated_at: '2026-11-24T12:00:00Z', host: [] }) })
  view()
  await flush()
  expect(screen.getByRole('alert')).toHaveTextContent('stats broke')
})

test('the page adds no interval of its own: one poller, the shared hook', async () => {
  const spy = vi.spyOn(globalThis, 'setInterval')
  stubFetch({ 'GET /api/system/stats': res({ host, containers: [], age_seconds: 1 }),
    [HKEY]: res({ range: '1h', generated_at: '2026-11-24T12:00:00Z', host: [] }) })
  view()
  await flush()
  expect(spy.mock.calls.filter((c) => c[1] === POLL_MS)).toHaveLength(1)
  expect(spy).toHaveBeenCalledTimes(1)
  spy.mockRestore()
})

const names = () => screen.getAllByRole('row').slice(1).map((r) => r.querySelector('td')?.textContent).filter((n) => n?.startsWith('hull-'))

test('the containers table sorts by CPU and by memory', async () => {
  const MiB = 1024 ** 2
  stubFetch({
    'GET /api/system/stats': res({
      host,
      age_seconds: 1,
      containers: [
        row({ name: 'hull-a', app: 'a', cpu_percent: 5, memory_used: 300 * MiB }),
        row({ name: 'hull-b', app: 'b', cpu_percent: 40, memory_used: 100 * MiB }),
        row({ name: 'hull-c', app: 'c', cpu_percent: null, memory_used: 900 * MiB }),
      ],
    }),
    [HKEY]: res({ range: '1h', generated_at: '2026-11-24T12:00:00Z', host: [] }),
  })
  view()
  await flush()
  expect(names()).toEqual(['hull-a', 'hull-b', 'hull-c']) // the sampler's order until asked
  const cpu = screen.getByRole('button', { name: 'CPU' })
  await act(async () => { cpu.click() })
  expect(names()).toEqual(['hull-c', 'hull-a', 'hull-b']) // no figure sorts below every figure
  expect(screen.getByRole('columnheader', { name: 'CPU' })).toHaveAttribute('aria-sort', 'ascending')
  await act(async () => { cpu.click() })
  expect(names()).toEqual(['hull-b', 'hull-a', 'hull-c'])
  expect(screen.getByRole('columnheader', { name: 'CPU' })).toHaveAttribute('aria-sort', 'descending')
  await act(async () => { screen.getByRole('button', { name: 'Memory' }).click() })
  expect(names()).toEqual(['hull-b', 'hull-a', 'hull-c'])
  await act(async () => { screen.getByRole('button', { name: 'Memory' }).click() })
  expect(names()).toEqual(['hull-c', 'hull-a', 'hull-b'])
})

test('the history panel charts the stored samples and repeats them as a table', async () => {
  stubFetch({ 'GET /api/system/stats': res({ host, containers: [], age_seconds: 1 }), [HKEY]: res(history()) })
  view()
  await flush()
  expect(screen.getByRole('img', { name: /CPU use: 2 samples from 10\.0% to 30\.0%, latest 30\.0%\./ })).toBeInTheDocument()
  expect(screen.getByRole('img', { name: /Memory use: 2 samples from 40\.0% to 50\.0%/ })).toBeInTheDocument()
  const details = screen.getAllByText('View as a table')[0].closest('details') as HTMLElement
  const table = within(details).getByRole('table', { name: 'CPU use per sample bucket, UTC' })
  expect(within(table).getByText('2023-11-14 22:13:20')).toBeInTheDocument()
  expect(within(table).getByText('2023-11-14 22:14:20')).toBeInTheDocument()
  expect(screen.getAllByText('View as a table')).toHaveLength(2)
})

test('history with no samples explains the sampler instead of drawing an empty frame', async () => {
  stubFetch({ 'GET /api/system/stats': res({ host, containers: [], age_seconds: 1 }),
    [HKEY]: res({ range: '1h', generated_at: '2026-11-24T12:00:00Z', host: [] }) })
  view()
  await flush()
  expect(screen.getByText(/No samples yet\. The sampler records one reading a minute/)).toBeInTheDocument()
  expect(screen.queryByRole('img', { name: /CPU use/ })).not.toBeInTheDocument()
})

test('a range button fetches that range and swaps the panel', async () => {
  stubFetch({
    'GET /api/system/stats': res({ host, containers: [], age_seconds: 1 }),
    [HKEY]: res(history()),
    'GET /api/system/stats/history?range=7d': res({ range: '7d', generated_at: '2026-11-24T12:00:00Z', host: [] }),
  })
  view()
  await flush()
  expect(screen.getByRole('button', { name: '1 h' })).toHaveAttribute('aria-pressed', 'true')
  await act(async () => { screen.getByRole('button', { name: '7 d' }).click() })
  await flush()
  expect(screen.getByRole('button', { name: '7 d' })).toHaveAttribute('aria-pressed', 'true')
  expect(screen.getByText(/No samples yet/)).toBeInTheDocument()
  expect(screen.queryByRole('img', { name: /CPU use/ })).not.toBeInTheDocument()
})

test('app history charts the picked app’s figures', async () => {
  const apps: Schemas['AppHistory'][] = [
    { app: 'sonarr', points: [
      { at: 1_700_000_000, cpu_percent: 12, mem_used: GiB, net_rx_bytes: 0, net_tx_bytes: 0 },
      { at: 1_700_000_060, cpu_percent: 18, mem_used: 2 * GiB, net_rx_bytes: 0, net_tx_bytes: 0 },
    ] },
    { app: 'radarr', points: [
      { at: 1_700_000_000, cpu_percent: 4, mem_used: 512 * 1024 ** 2, net_rx_bytes: 0, net_tx_bytes: 0 },
    ] },
  ]
  stubFetch({ 'GET /api/system/stats': res({ host, containers: [], age_seconds: 1 }), [HKEY]: res(history({ apps })) })
  view()
  await flush()
  const pick = screen.getByRole('combobox', { name: 'App history' })
  expect(pick).toHaveValue('sonarr')
  expect(screen.getByRole('img', { name: /sonarr CPU: 2 samples/ })).toBeInTheDocument()
  expect(screen.getByRole('img', { name: /sonarr memory: 2 samples from 1\.0 GiB to 2\.0 GiB/ })).toBeInTheDocument()
  await act(async () => { fireEvent.change(pick, { target: { value: 'radarr' } }) })
  expect(screen.getByRole('img', { name: /radarr CPU: 1 sample/ })).toBeInTheDocument()
})
