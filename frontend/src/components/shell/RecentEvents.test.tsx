import { screen, within } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import { res, stubFetch } from '../../test/helpers'
import { renderAt } from '../../test/render'
import { RecentEvents } from './RecentEvents'

afterEach(() => vi.unstubAllGlobals())

const URL = 'GET /api/activity?limit=5'
const item = (id: number) => ({
  id, action: `action-${id}`, actor: 'admin', detail: {}, target: id % 2 ? 'sonarr' : null,
  ts: new Date(Date.UTC(2026, 0, 1, 12, 0, id)).toISOString(),
})
const mount = () => renderAt(<RecentEvents onNavigate={vi.fn()} />, '/')

test('shows the newest five, never more', async () => {
  stubFetch({ [URL]: res({ items: [6, 5, 4, 3, 2, 1].map(item) }) })
  mount()
  expect(screen.getByText('Loading events…')).toBeInTheDocument()
  const rows = within(await screen.findByRole('list')).getAllByRole('listitem')
  expect(rows).toHaveLength(5)
  expect(rows[0]).toHaveTextContent('action-6')
  expect(rows[4]).toHaveTextContent('action-2')
})

test('says when there are none', async () => {
  stubFetch({ [URL]: res({ items: [] }) })
  mount()
  expect(await screen.findByText('No events yet.')).toBeInTheDocument()
})

test('says when they cannot be read, and still links to the audit log', async () => {
  stubFetch({ [URL]: res({ code: 'internal', message: 'down' }, 500) })
  mount()
  expect(await screen.findByText('Events are unavailable right now.')).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'Audit log' })).toHaveAttribute('href', '/audit')
})
