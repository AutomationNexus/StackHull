/* The schedule table on the Jobs page: closed and unread until opened, every trigger one short phrase, no button that acts. */
import { act, render, screen, within } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import { res, stubFetch } from '../../test/helpers'
import { ScheduledTasks } from './ScheduledTasks'

afterEach(() => vi.unstubAllGlobals())

const URL = 'GET /api/system/schedules'
const rows = [
  { name: 'backups.run', trigger: { kind: 'daily', at: '03:00' }, next_run: '2026-01-02T03:00:00Z' },
  { name: 'updates.check', trigger: { kind: 'interval', seconds: 21_600 }, next_run: null },
  { name: 'dns.refresh', trigger: { kind: 'interval', seconds: 300 }, next_run: null },
  { name: 'ticks', trigger: { kind: 'interval', seconds: 30 }, next_run: null },
  { name: 'manual', trigger: null, next_run: null },
]
/** Opened the way a browser reports it; jsdom sends no `toggle` for a click on the summary. */
const open = (container: HTMLElement) => {
  const d = container.querySelector('details')!
  act(() => {
    d.open = true
    d.dispatchEvent(new Event('toggle'))
  })
}

test('nothing is read before it is opened', () => {
  const f = stubFetch({ [URL]: res(rows) })
  const { container } = render(<ScheduledTasks />)
  expect(container.querySelector('details')).not.toHaveAttribute('open')
  expect(screen.queryByRole('table')).toBeNull()
  expect(f).not.toHaveBeenCalled()
})

test('each task has its plain and its own name, a phrase for its trigger and a UTC stamp', async () => {
  stubFetch({ [URL]: res(rows) })
  const { container } = render(<ScheduledTasks />)
  open(container)
  const table = within(await screen.findByRole('table', { name: 'Scheduled tasks' }))
  expect(table.getByText('Back up all apps')).toBeInTheDocument()
  expect(table.getByText('backups.run')).toBeInTheDocument()
  for (const t of ['daily at 03:00', 'every 6 h', 'every 5 min', 'every 30 s', 'manual only', '2026-01-02 03:00 UTC']) {
    expect(table.getByText(t)).toBeInTheDocument()
  }
  expect(table.getAllByText('never')).toHaveLength(4)
  expect(table.queryByRole('button')).toBeNull() // run-now stays an API/CLI action
})

test('nothing scheduled is its own sentence, and an error is an alert', async () => {
  stubFetch({ [URL]: res([]) })
  const first = render(<ScheduledTasks />)
  open(first.container)
  expect(await screen.findByText('Nothing is scheduled')).toBeInTheDocument()
  first.unmount()
  stubFetch({ [URL]: res({ code: 'internal', message: 'schedules down' }, 500) })
  open(render(<ScheduledTasks />).container)
  expect(await screen.findByRole('alert')).toHaveTextContent('schedules down')
})
