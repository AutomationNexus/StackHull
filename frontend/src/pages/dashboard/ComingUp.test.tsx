/* The timeline: what runs next, how the last backup went, and an honest word when nothing is planned. */
import { render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { expect, test } from 'vitest'
import type { Schemas } from '../../api/client'
import type { SystemInfoState } from '../../hooks/useSystemInfo'
import { ComingUp } from './ComingUp'
import type { Query } from './query'

type Sets = Schemas['BackupOut'][]
type Plans = Schemas['ScheduleOut'][]
const q = <T,>(data?: T, error?: string): Query<T> => ({ data, error, reload: () => undefined })
const sets = [
  { id: 'older', status: 'ok', started_at: '2026-01-01T00:00:00Z', finished_at: '2026-01-01T00:10:00Z', size: 1024, encrypted: true, apps: ['a', 'b'] },
  { id: 'newer', status: 'warn', started_at: '2026-01-02T00:00:00Z', finished_at: null, size: 2048, encrypted: false, apps: null },
] as unknown as Sets
const plans = [
  { name: 'updates.auto_apply', next_run: '2999-01-03T04:00:00Z' }, { name: 'backups.run', next_run: '2999-01-03T03:00:00Z' },
] as unknown as Plans

const show = (over: { schedules?: Query<Plans>; backups?: Query<Sets>; jobs?: number; auto?: number } = {}) => render(
  <MemoryRouter><ComingUp schedules={over.schedules ?? q(plans)} backups={over.backups ?? q(sets)} autoUpdates={over.auto ?? 0}
    info={{ data: { jobs_running: over.jobs ?? 0 } } as unknown as SystemInfoState} /></MemoryRouter>)

test('running jobs first, then the next runs in order, each with its exact time and a link', () => {
  show({ jobs: 2, auto: 3 })
  const rows = within(screen.getByRole('list', { name: 'Coming up' })).getAllByRole('listitem')
  expect(rows.map((r) => within(r).getByRole('link').textContent)).toEqual(['2 jobs running', 'Backup of all apps', 'Automatic updates of 3 apps'])
  expect(rows[1].querySelector('time')).toHaveAttribute('title', '2999-01-03 03:00 UTC')
  expect(within(rows[1]).getByRole('link')).toHaveAttribute('href', '/settings/backups')
  expect(screen.getByRole('link', { name: 'All scheduled tasks' })).toHaveAttribute('href', '/jobs')
})

test('the newest set is read by started_at, never by the list order', () => {
  const { container } = show()
  const last = container.querySelector('.dash-last') as HTMLElement
  expect(last).toHaveAttribute('title', 'Backup set newer')
  expect(last).toHaveTextContent('Last backup not finished, 2.0 KiB')
  expect(within(last).getByText('warn')).toHaveAttribute('data-tone', 'warn')
  expect(within(last).getByText('unencrypted')).toBeInTheDocument()
})

test('an encrypted set says so, counts its apps and links to its page', () => {
  const { container } = show({ backups: q([sets[0]]) })
  expect(screen.getByText('encrypted')).toBeInTheDocument()
  expect(container.querySelector('.dash-last')).toHaveTextContent(/ago, 1\.0 KiB, 2 apps/)
  expect(screen.getByRole('link', { name: 'Open Backups' })).toHaveAttribute('href', '/settings/backups')
})

test('no set and no schedule each say so; errors are alerts; a first load is busy', () => {
  const first = show({ schedules: q<Plans>([]), backups: q<Sets>([]) })
  expect(screen.getByText('No backup set yet.')).toBeInTheDocument()
  expect(screen.getByText('Backups are not scheduled.')).toBeInTheDocument()
  expect(screen.queryByRole('list')).toBeNull()
  first.unmount()
  const second = show({ schedules: q<Plans>(undefined, 'schedules down'), backups: q<Sets>(undefined, 'sets down') })
  expect(screen.getAllByRole('alert').map((a) => a.textContent)).toEqual(['schedules down', 'sets down'])
  expect(screen.queryByText('Backups are not scheduled.')).toBeNull() // not known, so not said
  second.unmount()
  show({ schedules: q<Plans>(), backups: q<Sets>() })
  expect(screen.getByRole('region', { name: 'Coming up' })).toHaveAttribute('aria-busy', 'true')
})
