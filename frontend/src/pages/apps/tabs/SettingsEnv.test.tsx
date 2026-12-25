import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type { Schemas } from '../../../api/client'
import { res, sent, stubFetch } from '../../../test/helpers'
import { Settings } from './Settings'

beforeEach(() => { document.cookie = 'hull_csrf=tok' })
afterEach(() => vi.unstubAllGlobals())

const app = { id: 'tuned', name: 'Tuned', group: 'network', requires: [], installed: true, has_icon: false, manifest_version: 1,
  last_job: null, deployment: null, containers: [], addresses: [], binds: [], capabilities: [],
  vpn_namespace_stale: false, vpn_applied: true } as unknown as Schemas['AppDetail']
const preview = res({ app: 'tuned', installed: true, missing_requires: [], order: ['tuned'], requires: [], will_connect_to: [], one_shot: [],
  capabilities: [], storage: {}, exposure: { mode: 'lan', allowed: ['lan'], url: '' }, auth: { mode: 'app', allowed: ['app'], bypass_paths: [] } })
const schema = [
  { key: 'strategy', env: 'LB', container: 'main', type: 'enum', default: 'session', choices: ['round_robin', 'session'], min: null, max: null, max_length: 256, label: 'Strategy', help: 'How to balance.' },
  { key: 'retries', env: 'R', container: 'main', type: 'int', default: null, choices: null, min: 0, max: 10, max_length: 256, label: 'Retries', help: '' },
  { key: 'debug', env: 'D', container: 'main', type: 'bool', default: false, choices: null, min: null, max: null, max_length: 256, label: 'Debug', help: '' },
]
const routes = (opts: object, sch: object[], extra: boolean) => ({
  'POST /api/apps/tuned/install/preview': preview,
  'GET /api/apps/tuned/options': res({ app: 'tuned', options: opts, gpu_modes: {}, settings_schema: sch, extra_env_enabled: extra }),
  'GET /api/updates': res([]),
  'GET /api/apps/tuned/options/network': res({}),
  'PUT /api/apps/tuned/options': res({ app: 'tuned', options: {}, changed: ['settings'], pending_redeploy: true, warnings: [] }),
})
const show = () => render(<Settings app={app} busy={false} onJob={vi.fn()} onChanged={vi.fn()} />)

test('hidden when the app declares no settings and no extra env', async () => {
  stubFetch(routes({}, [], false))
  show()
  await screen.findByRole('group', { name: 'Update profile' })
  expect(screen.queryByRole('region', { name: 'Options' })).toBeNull()
  expect(screen.queryByText('Extra environment variables')).toBeNull()
})

test('renders controls from the schema, saves only the touched keys and resets to default with null', async () => {
  const f = stubFetch(routes({ settings: { retries: 3 } }, schema, false))
  show()
  expect(await screen.findByText(/How to balance/)).toBeInTheDocument()
  expect(screen.getByLabelText('Retries')).toHaveValue(3)
  await userEvent.selectOptions(screen.getByLabelText('Strategy'), 'round_robin')
  await userEvent.click(screen.getByLabelText('Debug'))
  await userEvent.click(screen.getByRole('button', { name: 'Reset Retries to default' }))
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByText('Saved: settings.')).toBeInTheDocument()
  const body = JSON.parse(String(sent(f, 'PUT /api/apps/tuned/options')?.body))
  expect(body).toEqual({ settings: { strategy: 'round_robin', debug: true, retries: null } })
})

test('extra env table: secrets are masked, kept without a value, and new rows are sent', async () => {
  const f = stubFetch(routes({ extra_env: [{ name: 'A', secret: false, value: '1' }, { name: 'TOK', secret: true, value: { set: true } }] }, [], true))
  show()
  expect(await screen.findByText('Extra environment variables')).toBeInTheDocument()
  expect(screen.getAllByPlaceholderText('•••')).toHaveLength(1)
  await userEvent.click(screen.getByRole('button', { name: 'Add variable' }))
  const names = screen.getAllByLabelText('Name')
  await userEvent.type(names[2], 'B')
  await userEvent.type(screen.getAllByLabelText('Value')[2], 'two')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  await screen.findByText('Saved: settings.')
  const body = JSON.parse(String(sent(f, 'PUT /api/apps/tuned/options')?.body))
  expect(body.extra_env).toEqual([
    { name: 'A', secret: false, value: '1' }, { name: 'TOK', secret: true }, { name: 'B', secret: false, value: 'two' },
  ])
  expect(JSON.stringify(body)).not.toContain('"set"')
})

test('removing the last extra variable sends the empty list, and a saved secret does not stay in its field', async () => {
  const f = stubFetch(routes({ extra_env: [{ name: 'TOK', secret: true, value: { set: true } }] }, [], true))
  show()
  await userEvent.type(await screen.findByLabelText('Value'), 'hunter2')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  await screen.findByText('Saved: settings.')
  expect(screen.getByLabelText('Value')).toHaveValue('')
  await userEvent.click(screen.getByRole('button', { name: 'Remove TOK' }))
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  const bodies = () => f.mock.calls.filter((c) => c[1]?.method === 'PUT').map((c) => JSON.parse(String(c[1]?.body)))
  await vi.waitFor(() => expect(bodies()).toHaveLength(2))
  expect(bodies()[1]).toEqual({ extra_env: [] })
})

test('a declared secret is saved without its value staying on the page, and removed by its own button', async () => {
  const secret = { env: 'TMDB_KEY', label: 'TMDB key', help: 'From the TMDB site.', set: true, plain_text: false }
  const base = routes({}, [], true)
  const f = stubFetch({ ...base, 'GET /api/apps/tuned/options': res({
    app: 'tuned', gpu_modes: {}, settings_schema: [], extra_env_enabled: true, extra_env_declared: [secret],
    options: { extra_env: [{ name: 'A', secret: false, value: '1' }, { name: 'TMDB_KEY', secret: true, value: { set: true } }] },
  }) })
  show()
  await userEvent.type(await screen.findByLabelText('TMDB key'), 'hunter2')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  await screen.findByText('Saved: settings.')
  expect(screen.getByLabelText('TMDB key')).toHaveValue('')
  const remove = screen.getByRole('button', { name: 'Remove TMDB key' })
  remove.focus()
  await userEvent.keyboard('{Enter}')
  expect(screen.getByRole('button', { name: 'Keep TMDB key' })).toHaveFocus()
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  const bodies = () => f.mock.calls.filter((c) => c[1]?.method === 'PUT').map((c) => JSON.parse(String(c[1]?.body)))
  await vi.waitFor(() => expect(bodies()).toHaveLength(2))
  expect(bodies()).toEqual([
    { extra_env: [{ name: 'A', secret: false, value: '1' }, { name: 'TMDB_KEY', secret: true, value: 'hunter2' }] },
    { extra_env: [{ name: 'A', secret: false, value: '1' }] },
  ])
})
