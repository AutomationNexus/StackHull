/* One card per urgent item, each with exactly one action; a server address is a link only when it is an in-app path. */
import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, test, vi } from 'vitest'
import type { AttentionState } from '../../hooks/useAttention'
import { attentionItem, type AttentionItem } from '../../test/attention'
import { stubFetch } from '../../test/helpers'
import { NeedsYou } from './NeedsYou'

afterEach(() => vi.unstubAllGlobals())

const attention = (urgent: AttentionItem[], over: Partial<AttentionState> = {}): AttentionState => ({
  items: urgent, urgent, counts: { critical: 0, warning: urgent.length, info: 0 }, badge: urgent.length, generatedAt: '2026-01-01T12:00:00Z',
  loading: false, error: undefined, errorId: null, refreshing: false, reload: () => undefined, ...over,
})
const show = (urgent: AttentionItem[], over: Partial<AttentionState> = {}) =>
  render(<MemoryRouter><NeedsYou attention={attention(urgent, over)} names={new Map([['sonarr', 'Sonarr']])} /></MemoryRouter>)

test('the action is the server\'s step, else the app, else the attention page', () => {
  show([
    attentionItem({ id: '1', title: 'One', action: { label: 'Open the job', to: '/jobs/5' }, app_id: 'sonarr', since: '2020-01-01T00:00:00Z' }),
    attentionItem({ id: '2', title: 'Two', app_id: 'sonarr' }),
    attentionItem({ id: '3', title: 'Three' }),
    attentionItem({ id: '4', title: 'Four', action: { label: 'Go', to: 'https://evil.example.com' } }),
  ])
  const [one, two, three, four] = within(screen.getByRole('list', { name: 'Needs you' })).getAllByRole('listitem').map((c) => within(c))
  expect(one.getByRole('link', { name: 'Open the job' })).toHaveAttribute('href', '/jobs/5')
  expect(one.getByRole('link', { name: 'Open the job' })).toHaveAccessibleDescription(/^Warning:\s*One$/)
  expect(one.getByRole('link', { name: 'Sonarr' })).toHaveAttribute('href', '/apps/sonarr')
  expect(one.getByText(/d ago$/)).toHaveAttribute('datetime', '2020-01-01T00:00:00Z')
  expect(two.getByRole('link', { name: 'Open Sonarr' })).toHaveAttribute('href', '/apps/sonarr')
  expect(three.getByRole('link', { name: 'See details' })).toHaveAttribute('href', '/attention')
  expect(four.getByRole('link', { name: 'See details' })).toHaveAttribute('href', '/attention') // an outside address is no link
})

test('available updates open the safe-updates dialog instead of a link', async () => {
  stubFetch({})
  show([attentionItem({ kind: 'update.available', title: 'App updates available', action: { label: 'Updates', to: '/settings/updates' } })])
  fireEvent.click(screen.getByRole('button', { name: 'Safe updates…' }))
  expect(await screen.findByRole('dialog')).toBeInTheDocument()
})

test('nothing urgent renders nothing; an error before any answer is left to the hero', () => {
  expect(show([]).container).toBeEmptyDOMElement()
  expect(show([], { error: 'down', generatedAt: null }).container).toBeEmptyDOMElement()
})
