import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { configureClient } from '../../api/client'
import { res, sentCount, stubFetch } from '../../test/helpers'
import { AgentConfigPanel } from './AgentConfigPanel'

beforeEach(() => { document.cookie = 'hull_csrf=tok' })
afterEach(() => { vi.unstubAllGlobals(); configureClient({ onUnauthorized: () => {}, requestReauth: async () => false }) })

const KEY = 'GET /api/observe/agents/pve-a/config'
const agent = { id: 'pve-a', name: 'Proxmox A' }
const config = (files: { name: string; mode: string; content: string }[]) =>
  res({ agent_id: 'pve-a', kind: 'node', ingest_url: 'https://hub.example.com', config: '', files })
const FILES = [
  { name: 'hull.env', mode: '0600', content: 'HULL_INGEST_TOKEN=' },
  { name: 'config.alloy', mode: '0644', content: 'authorization = sys.env("HULL_INGEST_TOKEN")' },
]

function open(routes: Parameters<typeof stubFetch>[0]) {
  const f = stubFetch(routes)
  render(<AgentConfigPanel id="cfg-pve-a" agent={agent} />)
  return f
}

test('it reads the config once and says where the agent pushes', async () => {
  const f = open({ [KEY]: config(FILES) })
  expect(screen.getByRole('status')).toHaveTextContent('Reading the config of Proxmox A')
  expect(await screen.findByText('https://hub.example.com')).toBeInTheDocument()
  expect(sentCount(f, KEY)).toBe(1)
})

test('it lists the install commands by agent id, without a token or an address', async () => {
  open({ [KEY]: config(FILES) })
  const list = await screen.findByRole('list', { name: 'Install commands for Proxmox A' })
  expect(list).toHaveTextContent('hull observe agent token mint pve-a')
  expect(list).toHaveTextContent('hull observe agent bundle pve-a --out ./pve-a-agent')
  expect(list.textContent).not.toMatch(/hull_push_|https?:/)
})

test('config.alloy opens first, and every file has its mode, a tab and a labelled, focusable body', async () => {
  open({ [KEY]: config(FILES) })
  expect(await screen.findByLabelText('config.alloy contents')).toHaveTextContent('sys.env("HULL_INGEST_TOKEN")')
  expect(screen.getByText('File mode 0644')).toBeInTheDocument()
  expect(screen.getByRole('tab', { name: 'config.alloy' })).toHaveAttribute('aria-selected', 'true')
  await userEvent.click(screen.getByRole('tab', { name: 'hull.env' }))
  expect(screen.getByLabelText('hull.env contents')).toHaveTextContent('HULL_INGEST_TOKEN=')
  expect(screen.getByText('File mode 0600')).toBeInTheDocument()
  expect(screen.getByRole('tabpanel')).toHaveAccessibleName('hull.env')
})

test('Copied. is said of the file just copied, and not carried to the next tab', async () => {
  vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText: vi.fn(async () => undefined) } })
  open({ [KEY]: config(FILES) })
  await userEvent.click(await screen.findByRole('button', { name: 'Copy config.alloy' }))
  expect(await screen.findByText('Copied.')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('tab', { name: 'hull.env' }))
  expect(screen.queryByText('Copied.')).not.toBeInTheDocument()
})

test('the live regions are mounted before they speak, and only their text changes', async () => {
  vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText: vi.fn(async () => undefined) } })
  open({ [KEY]: config(FILES) })
  await screen.findByLabelText('config.alloy contents')
  const regions = screen.getAllByRole('status')
  expect(regions.length).toBeGreaterThan(0)
  for (const r of regions) expect(r).toBeEmptyDOMElement()
  await userEvent.click(screen.getByRole('button', { name: 'Copy config.alloy' }))
  await screen.findByText('Copied.')
  expect(screen.getAllByRole('status')).toEqual(regions) // the same elements, not new ones
  expect(regions.filter((r) => r.textContent === 'Copied.')).toHaveLength(1)
})

test('the file body is focusable and named by its file', async () => {
  open({ [KEY]: config(FILES) })
  const body = await screen.findByLabelText('config.alloy contents')
  expect(body).toHaveAttribute('tabindex', '0')
  expect(body).not.toHaveAttribute('role')
})

test('without a config.alloy the first file opens', async () => {
  open({ [KEY]: config([FILES[0]]) })
  expect(await screen.findByLabelText('hull.env contents')).toBeInTheDocument()
})

test('Copy puts the file or the command on the clipboard and says so', async () => {
  const writeText = vi.fn(async () => undefined)
  vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } })
  open({ [KEY]: config(FILES) })
  await userEvent.click(await screen.findByRole('button', { name: 'Copy config.alloy' }))
  expect(writeText).toHaveBeenCalledWith('authorization = sys.env("HULL_INGEST_TOKEN")')
  expect(await screen.findByText('Copied.')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Copy command: hull observe agent bundle pve-a --out ./pve-a-agent' }))
  expect(writeText).toHaveBeenLastCalledWith('hull observe agent bundle pve-a --out ./pve-a-agent')
})

test('a clipboard that refuses says to copy by hand', async () => {
  vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText: vi.fn(async () => { throw new Error('denied') }) } })
  open({ [KEY]: config(FILES) })
  await userEvent.click(await screen.findByRole('button', { name: 'Copy config.alloy' }))
  expect(await screen.findByText('Could not copy; select the text and copy it by hand.')).toBeInTheDocument()
})

test('an error from the hub is shown as an alert and offers no files', async () => {
  open({ [KEY]: res({ code: 'conflict', message: 'this hub has no URL an agent can push to' }, 409) })
  expect(await screen.findByRole('alert')).toHaveTextContent('this hub has no URL an agent can push to')
  expect(screen.queryByRole('tab')).not.toBeInTheDocument()
})
