import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, test, vi } from 'vitest'
import { configureClient } from '../../api/client'
import { res, sent, stubFetch } from '../../test/helpers'
import { AppNotes } from './AppNotes'

afterEach(() => { vi.unstubAllGlobals(); configureClient({ onUnauthorized: () => {}, requestReauth: async () => false }) })

const NOTES = 'GET /api/updates/sonarr/notes?container=main'
const REFRESH = 'GET /api/updates/sonarr/notes?container=main&refresh=true'
const ready = (over = {}) => res({
  state: 'ready', reason: null, source: 'LinuxServer/docker-sonarr', from_version: '4.0.1', to_version: '4.0.2',
  risk: { kind: 'breaking', note: 'the config moved' },
  notes: [{ version: '4.0.2', text: '**Breaking:** the config moved\n- more', risk: { kind: 'breaking', note: 'the config moved' } }],
  ...over,
})

test('nothing leaves the host until the button is pressed, then the notes read inside the panel', async () => {
  const f = stubFetch({ [NOTES]: ready() })
  render(<AppNotes app="sonarr" container="main" />)
  expect(f).not.toHaveBeenCalled()
  await userEvent.click(screen.getByRole('button', { name: 'Read release notes' }))
  expect(await screen.findByText('4.0.1 → 4.0.2', { exact: false })).toBeInTheDocument()
  expect(screen.getByRole('listitem')).toHaveTextContent('more') // the bullet renders as a list item now
  // The move's warning is the summary's to show, so it is not repeated inside the disclosure.
  expect(screen.queryByRole('alert')).toBeNull()
})

test('older notes kept over a failed read say when they were read and why', async () => {
  stubFetch({ [NOTES]: ready({ read_at: '2026-11-25T09:00:00Z', stale: "the GitHub API's rate limit is reached; try again later" }) })
  render(<AppNotes app="sonarr" container="main" />)
  await userEvent.click(screen.getByRole('button', { name: 'Read release notes' }))
  const banner = await screen.findByText(/so this is from the notes read 2026-11-25 09:00 UTC\.$/)
  expect(banner).toHaveAttribute('data-tone', 'warn')
  expect(banner).toHaveAttribute('role', 'status')
  expect(banner).toHaveTextContent("The newer read from GitHub failed (the GitHub API's rate limit is reached; try again later)")
  expect(screen.getByRole('listitem')).toHaveTextContent('more') // the bullet renders as a list item now
  expect(screen.queryByRole('alert')).toBeNull()  // a kept answer is a caution, not a failure
})

test('kept notes that do not cover the move still say the newer read failed, and offer a retry', async () => {
  const f = stubFetch({
    [NOTES]: res({ state: 'none', reason: 'no published note covers this move', source: 'LinuxServer/docker-sonarr',
      read_at: '2026-11-25T09:00:00Z', stale: "the GitHub API's rate limit is reached; try again later" }),
    [REFRESH]: ready(),
  })
  render(<AppNotes app="sonarr" container="main" />)
  await userEvent.click(screen.getByRole('button', { name: 'Read release notes' }))
  expect(await screen.findByText('no published note covers this move')).toBeInTheDocument()
  expect(screen.getByText(/so this is from the notes read 2026-11-25 09:00 UTC\.$/)).toHaveAttribute('data-tone', 'warn')
  await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
  expect(screen.getByRole('listitem')).toHaveTextContent('more')
  expect(sent(f, REFRESH)).toBeDefined()
})

test('fresh notes carry no older-notes mark', async () => {
  stubFetch({ [NOTES]: ready({ read_at: '2026-11-25T09:00:00Z', stale: null }) })
  render(<AppNotes app="sonarr" container="main" />)
  await userEvent.click(screen.getByRole('button', { name: 'Read release notes' }))
  expect(screen.getByRole('listitem')).toHaveTextContent('more')
  expect(screen.queryByText(/Older notes/)).toBeNull()
})

test('an app with no notes source says so, quietly', async () => {
  stubFetch({ [NOTES]: res({ state: 'none', reason: "this app's definition names no release-notes source" }) })
  render(<AppNotes app="sonarr" container="main" />)
  await userEvent.click(screen.getByRole('button', { name: 'Read release notes' }))
  expect(await screen.findByText("this app's definition names no release-notes source")).toBeInTheDocument()
  expect(screen.queryByRole('alert')).toBeNull()
})

test('an unreadable source names the reason and offers a retry that bypasses the cache', async () => {
  const f = stubFetch({
    [NOTES]: res({ state: 'unavailable', reason: "the GitHub API's rate limit is reached; try again later" }),
    [REFRESH]: res({ state: 'none', reason: 'no published note covers this move' }),
  })
  render(<AppNotes app="sonarr" container="main" />)
  await userEvent.click(screen.getByRole('button', { name: 'Read release notes' }))
  expect(await screen.findByRole('alert')).toHaveTextContent("the GitHub API's rate limit is reached")
  await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
  expect(await screen.findByText('no published note covers this move')).toBeInTheDocument()
  expect(sent(f, REFRESH)).toBeDefined()
})

test('no offer means there is nothing to read notes for', async () => {
  stubFetch({ 'GET /api/updates/sonarr/notes?container=db': res({ state: 'no_offer', source: 'LinuxServer/docker-sonarr' }) })
  render(<AppNotes app="sonarr" container="db" />)
  await userEvent.click(screen.getByRole('button', { name: 'Read release notes' }))
  expect(await screen.findByText('No version is on offer, so there is nothing to read notes for.')).toBeInTheDocument()
})
