/* the dashboard's activity feed: the newest six events in plain words, the raw row in the tooltip, a way to the full
   audit log, and the empty/error answers. How rows become events is tested in words.test.ts. */
import { render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { expect, test } from 'vitest'
import type { Schemas } from '../../api/client'
import { ActivityPanel } from './ActivityPanel'
import type { Query } from './query'

type Feed = Query<Schemas['ActivityList']>
const q = (data?: unknown, error?: string): Feed => ({ data: data as Schemas['ActivityList'], error, reload: () => undefined })
const item = (id: number) => ({
  id, ts: '2026-01-02T03:04:05Z', action: 'job.app.start.end', target: `app-${id}`, actor: 'admin', detail: { job_id: id, status: 'succeeded' },
})
const show = (activity: Feed, backups?: Schemas['BackupOut'][]) =>
  render(<MemoryRouter><ActivityPanel activity={activity} backups={backups} names={new Map([['app-0', 'Sonarr']])} /></MemoryRouter>)

test('the newest six events read in words, keep the raw row in the tooltip and link to the full log', () => {
  show(q({ items: Array.from({ length: 12 }, (_, i) => item(i)) }))
  const rows = within(screen.getByRole('list', { name: 'Recent activity' })).getAllByRole('listitem')
  expect(rows).toHaveLength(6)
  expect(rows[0]).toHaveTextContent('Sonarr started')
  expect(rows[0]).toHaveAttribute('title', '2026-01-02 03:04 UTC, job.app.start.end, by admin')
  expect(screen.queryByText('app-6 started')).toBeNull() // the seventh is not shown
  expect(screen.getByRole('link', { name: 'Open audit log' })).toHaveAttribute('href', '/audit')
})

test('the newest finished backup is an event too, though the scheduler\'s rows are left out', () => {
  show(q({ items: [] }), [
    { id: 'running', started_at: '2026-01-03T03:00:00Z', finished_at: null, status: 'running', size: 0 },
    { id: 'done', started_at: '2026-01-02T03:00:00Z', finished_at: '2026-01-02T03:05:00Z', status: 'ok', size: 2048 },
  ] as unknown as Schemas['BackupOut'][])
  expect(screen.getByText('Backup completed, 2.0 KiB')).toBeInTheDocument()
})

test('no rows is its own sentence, and an error is an alert beside it', () => {
  const first = show(q({ items: [] }))
  expect(screen.getByText('No activity yet')).toBeInTheDocument()
  first.unmount()
  show(q(undefined, 'activity is down'))
  expect(screen.getByRole('alert')).toHaveTextContent('activity is down')
})

test('a first load is busy, not empty', () => {
  show(q())
  expect(screen.getByRole('region', { name: 'Recent activity' })).toHaveAttribute('aria-busy', 'true')
})
