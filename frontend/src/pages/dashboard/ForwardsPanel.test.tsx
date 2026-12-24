import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, test, vi } from 'vitest'
import type { Schemas } from '../../api/client'
import { res, sent, stubFetch } from '../../test/helpers'
import { ForwardsPanel } from './ForwardsPanel'

type Row = Schemas['ForwardOut']
const row = (o: Partial<Row>): Row => ({
  id: 'app:443/tcp', app: 'app', port: 443, proto: 'tcp', need: 'required', probe: 'tls', families: ['v4'],
  verifiable: true, state: 'open', open: true, ...o,
})

afterEach(() => vi.unstubAllGlobals())

test('renders nothing when there are no notices', async () => {
  const f = stubFetch({ 'GET /api/system/forwards': res({ forwards: [] }) })
  const { container } = render(<ForwardsPanel />)
  await waitFor(() => expect(f).toHaveBeenCalled())
  expect(container).toBeEmptyDOMElement()
})

test('shows each state label and no address or domain', async () => {
  stubFetch({
    'GET /api/system/forwards': res({
      forwards: [
        row({ id: 'a:80/tcp', app: 'a', port: 80 }),
        row({ id: 'b:443/tcp', app: 'b', state: 'verified', open: false, vantage: 'tunnel', label: 'verified from outside' }),
        row({ id: 'c:443/tcp', app: 'c', state: 'verified', open: false, vantage: 'inside', label: 'verified from inside' }),
        row({ id: 'd:443/tcp', app: 'd', state: 'broken' }),
        row({ id: 'e:853/udp', app: 'e', port: 853, proto: 'udp', verifiable: false }),
        row({ id: 'f:853/udp', app: 'f', port: 853, proto: 'udp', verifiable: false, state: 'done', open: false }),
      ],
    }),
  })
  const { container } = render(<ForwardsPanel />)
  expect(await screen.findByText(/a 80\/tcp: needs forward/)).toBeInTheDocument()
  expect(screen.getByText(/b 443\/tcp: verified from outside/)).toBeInTheDocument()
  expect(screen.getByText(/c 443\/tcp: verified from inside/)).toBeInTheDocument()
  expect(screen.getByText(/d 443\/tcp: broken/)).toBeInTheDocument()
  expect(screen.getByText(/e 853\/udp: unverifiable/)).toBeInTheDocument()
  expect(screen.getByText(/f 853\/udp: ticked off by hand/)).toBeInTheDocument()
  expect(container.textContent).not.toMatch(/example\.com|\d+\.\d+\.\d+\.\d+|2001:/)
  // Unverified rows (needed, broken, unverifiable) can be ticked; verified rows cannot.
  expect(screen.getByRole('button', { name: 'Tick a 80/tcp' })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Tick d 443/tcp' })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Tick e 853/udp' })).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /Tick b 443\/tcp/ })).toBeNull()
  expect(screen.queryByRole('button', { name: /Tick c 443\/tcp/ })).toBeNull()
})

test('tick and untick call the PUT', async () => {
  const unticked = { forwards: [row({ id: 'e:853/udp', app: 'e', port: 853, proto: 'udp', verifiable: false })] }
  const ticked = { forwards: [{ ...unticked.forwards[0], state: 'done', open: false }] }
  const f = stubFetch({
    'GET /api/system/forwards': res(unticked),
    'PUT /api/system/forwards/e/853/udp': (init) => res(JSON.parse(String(init.body)).done ? ticked : unticked),
  })
  render(<ForwardsPanel />)
  await userEvent.click(await screen.findByRole('button', { name: 'Tick e 853/udp' }))
  expect(JSON.parse(String(sent(f, 'PUT /api/system/forwards/e/853/udp')?.body))).toEqual({ done: true })
  await userEvent.click(await screen.findByRole('button', { name: 'Untick e 853/udp' }))
  await waitFor(() => expect(screen.getByRole('button', { name: 'Tick e 853/udp' })).toBeInTheDocument())
  expect(f.mock.calls.filter((c) => c[1]?.method === 'PUT')).toHaveLength(2)
})

test('no_vantage reads as not confirmed and Mark all confirmed ticks every open port', async () => {
  const open = {
    forwards: [
      row({ id: 'a:80/tcp', app: 'a', port: 80, reason: 'no_vantage' }),
      row({ id: 'b:25/tcp', app: 'b', port: 25, reason: 'no_vantage' }),
      row({ id: 'c:443/tcp', app: 'c', state: 'verified', open: false, vantage: 'tunnel', label: 'verified from outside' }),
    ],
  }
  const done = { forwards: open.forwards.map((r) => (r.state === 'open' ? { ...r, state: 'done' as const, open: false } : r)) }
  const f = stubFetch({
    'GET /api/system/forwards': res(open),
    'PUT /api/system/forwards/a/80/tcp': res(open),
    'PUT /api/system/forwards/b/25/tcp': res(done),
  })
  render(<ForwardsPanel />)
  expect(await screen.findByText(/a 80\/tcp: not confirmed — can't test from here/)).toBeInTheDocument()
  expect(screen.queryByText(/needs forward/)).toBeNull()
  await userEvent.click(screen.getByRole('button', { name: 'Mark all confirmed' }))
  await waitFor(() => expect(screen.getByText(/a 80\/tcp: ticked off by hand/)).toBeInTheDocument())
  expect(f.mock.calls.filter((c) => c[1]?.method === 'PUT')).toHaveLength(2)
  expect(screen.queryByRole('button', { name: 'Mark all confirmed' })).toBeNull()
})

test('with nothing left open the panel is gone; the full list still has every row and its Untick', async () => {
  const f = stubFetch({ 'GET /api/system/forwards': res({ forwards: [
    row({ id: 'a:80/tcp', app: 'a', port: 80, state: 'done', open: false }),
    row({ id: 'b:443/tcp', app: 'b', state: 'verified', open: false, label: 'verified from outside' }),
  ] }) })
  const { container, rerender } = render(<ForwardsPanel />)
  await waitFor(() => expect(f).toHaveBeenCalled())
  await act(async () => undefined)
  expect(container).toBeEmptyDOMElement()
  rerender(<ForwardsPanel all />)
  expect(screen.getByRole('group', { name: 'All port forwards' })).toHaveTextContent('b 443/tcp: verified from outside')
  expect(screen.getByRole('button', { name: 'Untick a 80/tcp' })).toBeInTheDocument()
})

type Cell = Schemas['CellOut']
const cell = (family: 'v4' | 'v6', vantage: 'tunnel' | 'hairpin', state: Cell['state'], reason?: string): Cell => ({
  cell: `${family}_${vantage}` as Cell['cell'], family, vantage, state, reason,
})
const verifiedRow = (cells: Cell[]) =>
  row({ id: 'a:853/udp', app: 'a', port: 853, proto: 'udp', state: 'verified', open: false, label: 'verified from outside', cells })

test('matrix: all four cells verified, with the vantage in the word', async () => {
  stubFetch({
    'GET /api/system/forwards': res({
      forwards: [verifiedRow([
        cell('v4', 'tunnel', 'verified'), cell('v6', 'tunnel', 'verified'),
        cell('v4', 'hairpin', 'verified'), cell('v6', 'hairpin', 'verified'),
      ])],
    }),
  })
  render(<ForwardsPanel all />)
  const group = await screen.findByRole('group', { name: 'a 853/udp probe results' })
  expect(group.querySelectorAll('.fwd-cell')).toHaveLength(4)
  expect(screen.getAllByText('verified (outside)')).toHaveLength(2)
  expect(screen.getAllByText('verified (inside)')).toHaveLength(2)
  // An inside-only proof is distinct from an outside one: its own tone, and a note that outside is untested.
  const inside = screen.getByRole('img', { name: 'a 853/udp IPv4, VPN off: verified (inside), proved from inside the network; outside traffic not tested' })
  expect(inside).toHaveAttribute('title', 'proved from inside the network; outside traffic not tested')
  expect(inside.querySelector('.badge')).toHaveAttribute('data-tone', 'accent')
  expect(screen.getByRole('img', { name: 'a 853/udp IPv4, VPN on: verified (outside)' }).querySelector('.badge')).toHaveAttribute('data-tone', 'ok')
})

test('matrix: mixed states with reasons in the title', async () => {
  stubFetch({
    'GET /api/system/forwards': res({
      forwards: [verifiedRow([
        cell('v4', 'tunnel', 'verified'),
        cell('v6', 'tunnel', 'no_vantage', 'no_tunnel'),
        cell('v4', 'hairpin', 'inconclusive', 'no_arrival'),
        cell('v6', 'hairpin', 'config_ok'),
      ])],
    }),
  })
  render(<ForwardsPanel all />)
  const noV = await screen.findByRole('img', { name: 'a 853/udp IPv6, VPN on: no vantage, no tunnel' })
  expect(noV).toHaveAttribute('title', 'no tunnel')
  expect(screen.getByRole('img', { name: /IPv4, VPN off: inconclusive, no arrival/ })).toHaveAttribute('title', 'no arrival')
  expect(screen.getByRole('img', { name: 'a 853/udp IPv6, VPN off: config ok' })).toBeInTheDocument()
})

test('matrix: config_bad shows the exact reason and is not colour-only', async () => {
  stubFetch({
    'GET /api/system/forwards': res({
      forwards: [row({
        id: 'b:853/udp', app: 'b', port: 853, proto: 'udp', state: 'broken',
        cells: [cell('v6', 'hairpin', 'config_bad', 'not_listening')],
      })],
    }),
  })
  render(<ForwardsPanel />)
  const bad = await screen.findByRole('img', { name: 'b 853/udp IPv6, VPN off: config bad, not listening' })
  expect(bad).toHaveAttribute('title', 'not listening')
  expect(bad).toHaveTextContent('config bad')
  // The three cells the API did not return read unknown.
  expect(screen.getAllByText('unknown')).toHaveLength(3)
})

test('empty or absent cells fall back to the plain row', async () => {
  stubFetch({
    'GET /api/system/forwards': res({
      forwards: [row({ id: 'a:80/tcp', app: 'a', port: 80, cells: [] }), row({ id: 'b:80/tcp', app: 'b', port: 80 })],
    }),
  })
  render(<ForwardsPanel />)
  expect(await screen.findByText(/a 80\/tcp: needs forward/)).toBeInTheDocument()
  expect(screen.queryByRole('group')).toBeNull()
})

test('matrix a11y: every cell has a label naming app, family, vantage and state; no address in the DOM', async () => {
  stubFetch({
    'GET /api/system/forwards': res({ forwards: [verifiedRow([cell('v4', 'tunnel', 'failed', 'no_arrival')])] }),
  })
  const { container } = render(<ForwardsPanel all />)
  await screen.findByRole('group', { name: 'a 853/udp probe results' })
  const imgs = screen.getAllByRole('img')
  expect(imgs).toHaveLength(4)
  for (const i of imgs) expect(i.getAttribute('aria-label')).toMatch(/^a 853\/udp IPv[46], VPN o(n|ff): /)
  expect(screen.getByRole('img', { name: /IPv4, VPN on: failed, no arrival/ })).toBeInTheDocument()
  expect(container.textContent).not.toMatch(/example\.com|\d+\.\d+\.\d+\.\d+|2001:/)
})
