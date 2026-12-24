import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createMemoryRouter } from 'react-router'
import { RouterProvider } from 'react-router/dom'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { res, sent, stubEventSource, stubFetch } from '../../test/helpers'
import { renderAt, Where } from '../../test/render'
import { AppDetail } from './AppDetail'

beforeEach(() => {
  document.cookie = 'hull_csrf=tok'
  stubEventSource()
})
afterEach(() => vi.unstubAllGlobals())

const body = {
  id: 'heimdall', name: 'Heimdall', group: 'manage', requires: [], installed: true, has_icon: true, manifest_version: 1, last_job: null,
  deployment: { rev: 1, status: 'active', images: {}, created_at: null }, capabilities: [], folders: [], binds: [], addresses: [],
  containers: [{ name: 'heimdall', state: 'running', health: 'healthy', started_at: null }],
}
// Only the list has an app's address; the detail answer has none.
const LISTED = { id: 'heimdall', name: 'Heimdall', group: 'manage', installed: true, state: 'running', url: 'https://heimdall.example.com', lan_port: null }
const routes = (over: object = {}) => ({ 'GET /api/apps?installed=true': res({ apps: [LISTED] }), 'GET /api/apps/heimdall': res({ ...body, ...over }), 'GET /api/apps/heimdall/checklist': res({ app: 'heimdall', items: [] }) })
const at = () => renderAt(<AppDetail />, '/apps/heimdall', '/apps/:id')

test('the header leads back, opens the app and holds the everyday actions', async () => {
  const f = stubFetch({ ...routes(), 'POST /api/apps/heimdall/redeploy': res({ job_id: 4 }, 202), 'GET /api/jobs/4': res({ id: 4, kind: 'app.redeploy', status: 'running' }) })
  at()
  expect(await screen.findByRole('link', { name: 'Open Heimdall' })).toHaveAttribute('href', expect.stringMatching(/^https:\/\/heimdall\.example\.com\/?$/))
  expect(screen.getByRole('link', { name: 'Installed apps' })).toHaveAttribute('href', '/apps')
  await userEvent.click(screen.getByRole('button', { name: 'Actions for Heimdall' }))
  await userEvent.click(screen.getByRole('button', { name: 'Redeploy Heimdall' }))
  await waitFor(() => expect(sent(f, 'POST /api/apps/heimdall/redeploy')).toBeDefined())
  await userEvent.click(screen.getByRole('button', { name: 'Actions for Heimdall' }))
  expect(screen.getByRole('button', { name: 'Restart Heimdall' })).toBeDisabled() // its job is running
})

test('without an address in the list there is no Open link, and the page stays whole', async () => {
  stubFetch({ ...routes(), 'GET /api/apps?installed=true': res({ code: 'internal', message: 'list broke' }, 500) })
  at()
  expect(await screen.findByRole('button', { name: 'Actions for Heimdall' })).toBeInTheDocument()
  expect(screen.queryByRole('link', { name: 'Open Heimdall' })).toBeNull()
  expect(screen.queryByText('list broke')).toBeNull()
})

test('a refused action is said, and the rest of the actions are one step away', async () => {
  stubFetch({ ...routes(), 'POST /api/apps/heimdall/start': res({ code: 'conflict', message: 'An update is running' }, 409) })
  at()
  await userEvent.click(await screen.findByRole('button', { name: 'Actions for Heimdall' }))
  await userEvent.click(screen.getByRole('button', { name: 'Start Heimdall' }))
  expect(await screen.findByText('An update is running')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Actions for Heimdall' }))
  await userEvent.click(screen.getByRole('button', { name: 'Update, roll back or remove…' }))
  expect(screen.getByRole('tab', { name: 'Actions' })).toHaveAttribute('aria-selected', 'true')
})

test('an app that is not installed has no menu', async () => {
  stubFetch(routes({ installed: false, containers: [], deployment: null }))
  at()
  await screen.findByRole('heading', { name: 'Heimdall' })
  await screen.findByRole('tab', { name: 'Overview' })
  expect(screen.queryByRole('button', { name: 'Actions for Heimdall' })).toBeNull()
})

const editable = () => ({
  ...routes(), 'GET /api/updates': res([{ app: 'heimdall', profile: 'notify' }]), 'GET /api/apps/heimdall/options/network': res({}),
  'GET /api/apps/heimdall/options': res({ app: 'heimdall', options: {}, gpu_modes: null, settings_schema: [], extra_env_enabled: false }),
  'POST /api/apps/heimdall/install/preview': res({ app: 'heimdall', installed: true, exposure: { mode: 'domain', allowed: ['domain'], url: '' }, auth: { mode: 'sso', allowed: ['sso'], bypass_paths: [] } }),
})

test('leaving the Settings tab with unsaved edits asks first', async () => {
  stubFetch(editable())
  at()
  await userEvent.click(await screen.findByRole('tab', { name: 'Settings' }))
  await userEvent.click(await screen.findByRole('checkbox', { name: 'Automatic updates' }))
  await userEvent.click(screen.getByRole('tab', { name: 'Overview' }))
  await userEvent.click(within(screen.getByRole('dialog', { name: 'Leave without saving?' })).getByRole('button', { name: 'Stay' }))
  expect(screen.getByRole('checkbox', { name: 'Automatic updates' })).toBeChecked()
  await userEvent.click(screen.getByRole('tab', { name: 'Overview' }))
  await userEvent.click(screen.getByRole('button', { name: 'Leave' }))
  expect(screen.getByRole('tab', { name: 'Overview' })).toHaveAttribute('aria-selected', 'true')
})

// The save bar guards the way out of the page, the page itself guards its tabs: never both for one click.
test('with unsaved edits a tab and a link each ask once, and nothing asks again after leaving', async () => {
  stubFetch(editable())
  const router = createMemoryRouter([{ path: '/apps/:id', element: <AppDetail /> }, { path: '*', element: <Where /> }], { initialEntries: ['/apps/heimdall'] })
  render(<RouterProvider router={router} />)
  const edit = async () => {
    await userEvent.click(await screen.findByRole('tab', { name: 'Settings' }))
    await userEvent.click(await screen.findByRole('checkbox', { name: 'Automatic updates' }))
  }
  const back = () => userEvent.click(screen.getByRole('link', { name: 'Installed apps' }))

  await edit()
  await userEvent.click(screen.getByRole('tab', { name: 'Overview' }))
  expect(screen.getAllByRole('dialog')).toHaveLength(1)
  await userEvent.click(screen.getByRole('button', { name: 'Leave' }))
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(screen.getByRole('tab', { name: 'Overview' })).toHaveAttribute('aria-selected', 'true')

  await edit()
  await back()
  expect(screen.getAllByRole('dialog')).toHaveLength(1)
  await userEvent.click(screen.getByRole('button', { name: 'Stay here' }))
  expect(screen.getByRole('checkbox', { name: 'Automatic updates' })).toBeChecked()

  await userEvent.click(screen.getByRole('tab', { name: 'Logs' }))
  await userEvent.click(screen.getByRole('button', { name: 'Leave' }))
  await back()
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(await screen.findByTestId('where')).toHaveTextContent('/apps')
})
