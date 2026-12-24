import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { res, sent, stubFetch } from '../../test/helpers'
import { NetGrants } from './NetGrants'

beforeEach(() => { document.cookie = 'hull_csrf=tok' })
afterEach(() => vi.unstubAllGlobals())

const inTen = () => new Date(Date.now() + 10 * 60_000).toISOString()
const GRANT = { id: 3, tool: 'firefox', app: 'plex', network: 'hull-media', expires_at: inTen(), seconds_left: 600, reachable_apps: ['plex', 'tautulli'] }
const APPS = { apps: [{ id: 'firefox', installed: true }, { id: 'plex', installed: true }, { id: 'sonarr', installed: true }] }

test('lists a grant with its countdown and the whole network it opens, and revokes it', async () => {
  const f = stubFetch({
    'GET /api/network/grants': res({ grants: [GRANT] }),
    'GET /api/apps?installed=true': res(APPS),
    'DELETE /api/network/grants/3': res({ ...GRANT, seconds_left: 0 }),
  })
  render(<NetGrants />)
  expect(await screen.findByText('firefox → plex')).toBeInTheDocument()
  expect(screen.getByLabelText('Temporary access grants')).toHaveTextContent('every app on hull-media')
  expect(screen.getByLabelText('Temporary access grants')).toHaveTextContent(/10 min left/)
  await userEvent.click(screen.getByRole('button', { name: 'Revoke firefox on hull-media' }))
  await waitFor(() => expect(sent(f, 'DELETE /api/network/grants/3')).toBeDefined())
})

test('the form needs a tool and an app, and refuses the same app twice', async () => {
  stubFetch({ 'GET /api/network/grants': res({ grants: [] }), 'GET /api/apps?installed=true': res(APPS) })
  render(<NetGrants />)
  await userEvent.click(await screen.findByRole('button', { name: 'Grant access' }))
  const submit = within(screen.getByRole('dialog', { name: 'Grant temporary access' })).getByRole('button', { name: 'Grant access' })
  expect(submit).toBeDisabled()
  await screen.findAllByRole('option', { name: 'firefox' })
  await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Tool' }), 'firefox')
  await userEvent.selectOptions(screen.getByRole('combobox', { name: 'App' }), 'firefox')
  expect(await screen.findByText('The tool and the app must be different apps.')).toBeInTheDocument()
  expect(submit).toBeDisabled()
  await userEvent.selectOptions(screen.getByRole('combobox', { name: 'App' }), 'plex')
  expect(screen.queryByText('The tool and the app must be different apps.')).not.toBeInTheDocument()
  expect(submit).toBeEnabled()
})

test('granting posts the duration and says what it opened until', async () => {
  const created = { ...GRANT, seconds_left: 3600 }
  const f = stubFetch({
    'GET /api/network/grants': res({ grants: [] }),
    'GET /api/apps?installed=true': res(APPS),
    'POST /api/network/grants': res(created),
  })
  render(<NetGrants />)
  await userEvent.click(await screen.findByRole('button', { name: 'Grant access' }))
  await screen.findAllByRole('option', { name: 'firefox' })
  await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Tool' }), 'firefox')
  await userEvent.selectOptions(screen.getByRole('combobox', { name: 'App' }), 'plex')
  await userEvent.selectOptions(screen.getByRole('combobox', { name: 'For' }), '60')
  await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Grant access' }))
  expect(await screen.findByText(/firefox can now reach every app on hull-media \(plex, tautulli\) until /))
    .toBeInTheDocument()
  expect(JSON.parse(String(sent(f, 'POST /api/network/grants')?.body))).toEqual({ tool: 'firefox', app: 'plex', minutes: 60 })
})

test('the dialog itself says how much a grant opens, before anything is chosen', async () => {
  stubFetch({ 'GET /api/network/grants': res({ grants: [] }), 'GET /api/apps?installed=true': res(APPS) })
  render(<NetGrants />)
  await userEvent.click(await screen.findByRole('button', { name: 'Grant access' }))
  expect(within(screen.getByRole('dialog', { name: 'Grant temporary access' })).getByText(/raw internal access, both ways, for the whole network/)).toBeVisible()
})
