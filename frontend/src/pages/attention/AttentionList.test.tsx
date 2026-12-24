import { fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, test, vi } from 'vitest'
import { attentionItem, type AttentionItem } from '../../test/attention'
import { res, stubFetch } from '../../test/helpers'
import { AttentionList } from './AttentionList'

function mount(items: AttentionItem[]) {
  return render(<MemoryRouter><AttentionList items={items} /></MemoryRouter>)
}

afterEach(() => vi.useRealTimers())

const kindIconOf = (row: HTMLElement) => row.querySelector('svg.attention-kind')?.innerHTML

// Test 5
test('an unknown kind still renders its title and detail, with the same generic icon for every unknown kind', () => {
  mount([
    attentionItem({ id: 'a', kind: 'ports.legacy', title: 'Legacy ports', detail: 'Two ports use the old mapping.' }),
    attentionItem({ id: 'b', kind: 'zzz.future', severity: 'info', title: 'Something new', detail: 'A kind from a newer server.' }),
    attentionItem({ id: 'c', kind: 'cert.expiring', title: 'Certificate default is expiring', detail: 'Expires in 5 day(s).' }),
  ])
  const [legacy, future, known] = screen.getAllByRole('listitem')
  expect(legacy).toHaveTextContent('Legacy ports')
  expect(legacy).toHaveTextContent('Two ports use the old mapping.')
  expect(future).toHaveTextContent('Something new')
  expect(future).toHaveTextContent('A kind from a newer server.')
  expect(kindIconOf(legacy)).toBeTruthy()
  expect(kindIconOf(legacy)).toBe(kindIconOf(future))
  expect(kindIconOf(known)).not.toBe(kindIconOf(legacy))
})

// Test 6
test('an unsafe action address renders the row with no link at all', () => {
  const hostile = ['//evil.example.com', 'https://evil.example.com', 'javascript:alert(1)', '/a b', '/a\\b', '']
  for (const to of [...hostile, 42, null, undefined, {}]) {
    const { unmount } = mount([attentionItem({ title: 'Row stays', action: { label: 'Do it', to } as never })])
    const row = screen.getByRole('listitem')
    expect(row, JSON.stringify(to)).toHaveTextContent('Row stays')
    expect(within(row).queryByRole('link')).toBeNull()
    expect(row.querySelector('a')).toBeNull()
    unmount()
  }
})

test('a safe action is an in-app router link: no foreign href, no target', () => {
  mount([attentionItem({ action: { label: 'Open the logs', to: '/apps/sonarr?tab=Logs' } })])
  const link = screen.getByRole('link', { name: 'Open the logs' })
  expect(link).toHaveAttribute('href', '/apps/sonarr?tab=Logs')
  expect(link).not.toHaveAttribute('target')
  expect(link.getAttribute('href')).not.toMatch(/^[a-z]+:|^\/\//i)
})

test('a row without an action, app or time renders just its text', () => {
  mount([attentionItem({ title: 'Quiet row', action: null, app_id: null, since: null })])
  const row = screen.getByRole('listitem')
  expect(row).toHaveTextContent('Quiet row')
  expect(within(row).queryByRole('link')).toBeNull()
  expect(row.querySelector('time')).toBeNull()
})

test('the app id links to the app and is URL-encoded', () => {
  mount([
    attentionItem({ id: 'a', app_id: 'sonarr' }),
    attentionItem({ id: 'b', app_id: 'we ird/id?x=1#y' }),
  ])
  const links = screen.getAllByRole('link')
  expect(links[0]).toHaveAttribute('href', '/apps/sonarr')
  expect(links[1]).toHaveAttribute('href', '/apps/we%20ird%2Fid%3Fx%3D1%23y')
})

test('server text is rendered as text, never as markup', () => {
  mount([attentionItem({ title: '<img src=x onerror=alert(1)>', detail: '<b>bold</b>' })])
  const row = screen.getByRole('listitem')
  expect(row.querySelector('img')).toBeNull()
  expect(row.querySelector('b')).toBeNull()
  expect(row).toHaveTextContent('<img src=x onerror=alert(1)>')
})

// Test 7
test('severity is an icon and a word, never colour alone', () => {
  mount([
    attentionItem({ id: 'c', severity: 'critical' }),
    attentionItem({ id: 'w', severity: 'warning' }),
    attentionItem({ id: 'i', severity: 'info' }),
  ])
  const rows = screen.getAllByRole('listitem')
  const shapes = new Set<string>()
  rows.forEach((row, n) => {
    const icon = row.querySelector('svg.attention-sev')
    expect(icon).not.toBeNull()
    expect(icon).toHaveAttribute('aria-hidden', 'true')
    shapes.add(icon?.innerHTML ?? '')
    expect(row.querySelector('.sr-only')).toHaveTextContent(['Critical', 'Warning', 'Info'][n] ?? '?')
    expect(row).toHaveAttribute('data-severity', ['critical', 'warning', 'info'][n])
  })
  expect(shapes.size).toBe(3)
})

test('a severity this build does not know is shown as info instead of throwing', () => {
  mount([attentionItem({ severity: 'catastrophic' as never, title: 'From the future' })])
  const row = screen.getByRole('listitem')
  expect(row).toHaveTextContent('From the future')
  expect(row.querySelector('.sr-only')).toHaveTextContent('Info')
})

// Test 8
test('since is a <time> with a relative reading as its text and the UTC stamp on focus', () => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date('2026-01-01T12:00:00Z'))
  mount([attentionItem({ since: '2026-01-01T09:00:00Z' })])
  const time = screen.getByText('3 h ago')
  expect(time.tagName).toBe('TIME')
  expect(time).toHaveAttribute('datetime', '2026-01-01T09:00:00Z')
  fireEvent.focus(time)
  expect(screen.getByRole('tooltip', { hidden: true })).toHaveTextContent('2026-01-01 09:00 UTC')
})

test('a null or unparsable since renders no <time>', () => {
  mount([attentionItem({ id: 'a', since: null }), attentionItem({ id: 'b', since: 'not a date' })])
  expect(document.querySelector('time')).toBeNull()
})

const updateRow = (over: Partial<AttentionItem> = {}) =>
  attentionItem({ id: 'update.available', kind: 'update.available', severity: 'info', title: 'App updates available',
    detail: '2 app(s) have an update, 1 safe to apply.', action: { label: 'Review updates', to: '/settings/updates' }, ...over })

const plan = (entries: number, gated = 0) => ({
  entries: Array.from({ length: entries }, (_, i) => ({
    app: `app${String(i)}`, container: 'main', image: `example/app${String(i)}`,
    current: '1.0.0', target: '1.0.1', version: '1.0.1', bump: 'patch',
  })),
  gated: Array.from({ length: gated }, () => ({ app: 'plex', tag: '1.44', reason: 'major' })),
  health_timeout: 300, window: '03:00-05:00',
})

test('an update row takes the action itself: preview the safe plan, then queue it', async () => {
  const f = stubFetch({
    'GET /api/updates/plan': res(plan(2, 1)),
    'POST /api/updates/apply': res({ job_ids: [31, 32] }, 202),
  })
  const changed = vi.fn()
  render(<MemoryRouter><AttentionList items={[updateRow()]} onChanged={changed} /></MemoryRouter>)
  await userEvent.click(screen.getByRole('button', { name: 'Safe updates…' }))
  expect(screen.getByRole('heading', { name: 'Apply safe updates' })).toBeInTheDocument()
  expect(await screen.findByText('app0 main 1.0.0 → 1.0.1 (patch)')).toBeInTheDocument()
  expect(screen.getByText(/Left for a manual apply: plex 1.44 \(a major release\)/)).toBeInTheDocument()
  const apply = screen.getByRole('button', { name: 'Apply 2 safe updates' })
  await userEvent.click(apply)
  expect(await screen.findByText('Queued 2 update jobs.')).toBeInTheDocument()
  expect(f.mock.calls.filter((c) => c[0] === '/api/updates/apply')).toHaveLength(1)
  const body = JSON.parse(String(f.mock.calls.find((c) => c[0] === '/api/updates/apply')?.[1]?.body))
  expect(body).toEqual({ all: true, safe: true })
  expect(screen.getByRole('link', { name: 'Job 31' })).toHaveAttribute('href', '/jobs/31')
  expect(changed).toHaveBeenCalledTimes(1) // the page re-reads the list after the host changed
})

test('nothing safe is said plainly: no apply button at all', async () => {
  stubFetch({ 'GET /api/updates/plan': res(plan(0, 2)) })
  render(<MemoryRouter><AttentionList items={[updateRow()]} /></MemoryRouter>)
  await userEvent.click(screen.getByRole('button', { name: 'Safe updates…' }))
  expect(await screen.findByText('Nothing is safe to apply right now.')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /Apply \d+ safe/ })).toBeNull()
})

test('only an update row carries the inline action', () => {
  mount([attentionItem(), attentionItem({ id: 'cert', kind: 'cert.expiring' })])
  expect(screen.queryByRole('button', { name: 'Safe updates…' })).toBeNull()
})
