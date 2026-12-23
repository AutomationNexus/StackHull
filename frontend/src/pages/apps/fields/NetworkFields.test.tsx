import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useEffect, useState } from 'react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { res, sent, stubFetch } from '../../../test/helpers'
import { networkFrom, networkOut, type Errors, type NetworkDraft, type Row } from './model'
import { NetworkFields } from './NetworkFields'

beforeEach(() => { document.cookie = 'hull_csrf=tok' })
afterEach(() => vi.unstubAllGlobals())

const stored = { static_v4: '172.20.0.9', binds: [{ container: 'main', container_port: 80, proto: 'tcp', host_port: 8080, family: 'both' }], attach: [] }

const seen = vi.fn<(v: NetworkDraft) => void>()
/** What a save would send now. */
const now = () => seen.mock.lastCall![0]
/** The page's part: it holds the values. */
function Held({ from = stored, errors = {}, busy = false }: { from?: Row; errors?: Errors; busy?: boolean }) {
  const [value, setValue] = useState(() => networkFrom(from))
  useEffect(() => seen(value), [value])
  return <NetworkFields app="x" stored={from} value={value} errors={errors} busy={busy} onChange={(k, v) => setValue((d) => ({ ...d, [k]: v }))} />
}

test('Preview shows the diff of what is typed, and the next edit takes it away', async () => {
  const f = stubFetch({ 'POST /api/apps/x/options/network/preview': res({ app: 'x', lines: ['- 8080', '+ 8081'] }) })
  render(<Held />)
  const port = screen.getByLabelText('Host port')
  await userEvent.clear(port)
  await userEvent.type(port, '8081')
  await userEvent.click(screen.getByRole('button', { name: 'Preview network changes' }))
  expect(await screen.findByLabelText('Network changes')).toHaveTextContent('+ 8081')
  expect(JSON.parse(String(sent(f, 'POST /api/apps/x/options/network/preview')?.body)).binds[0].host_port).toBe(8081)
  await userEvent.type(screen.getByLabelText('Extra networks'), 'media')
  expect(screen.queryByLabelText('Network changes')).toBeNull()
})

test('ports are added and removed, and a static address goes back to automatic', async () => {
  stubFetch({})
  render(<Held />)
  await userEvent.click(screen.getByRole('button', { name: 'Add port' }))
  expect(now().binds).toHaveLength(2)
  await userEvent.click(screen.getByRole('button', { name: 'Remove port 1' }))
  expect(now().binds).toEqual([{ container: 'main', proto: 'tcp', family: 'both' }])
  await userEvent.click(screen.getByRole('button', { name: 'Reset Static IPv4 to default' }))
  expect(networkOut(stored, now()).static_v4).toBeNull()
})

test('an address per container is text, and goes back as it came with every other key the form does not edit', () => {
  stubFetch({})
  const from = { ...stored, static_v4: { main: '172.20.0.9', db: '172.20.0.10' }, host_ip_v4: '192.0.2.1' }
  render(<Held from={from} />)
  expect(screen.getByRole('group', { name: 'Static IPv4' })).toHaveTextContent('main: 172.20.0.9, db: 172.20.0.10')
  expect(screen.queryByRole('textbox', { name: 'Static IPv4' })).toBeNull()
  expect(networkOut(from, now())).toMatchObject({ static_v4: from.static_v4, host_ip_v4: '192.0.2.1' })
})

test('a 422 lands under the field it names', async () => {
  stubFetch({
    'POST /api/apps/x/options/network/preview': res({
      code: 'validation_error', message: 'invalid network options',
      detail: { errors: [{ loc: ['network', 'binds', '0', 'host_port'], msg: 'port 8080 is taken', type: 'value_error' }] },
    }, 422),
  })
  render(<Held />)
  await userEvent.click(screen.getByRole('button', { name: 'Preview network changes' }))
  expect(await screen.findByText('port 8080 is taken')).toBeInTheDocument()
})

test('a shared-VPN member that sets an address of its own gets the vpn.mode 422 on the form', () => {
  stubFetch({})
  render(<Held errors={{ 'vpn.mode': ['a shared-VPN member has no address of its own; clear network.static_v4/static_v6'] }} />)
  expect(screen.getByText(/a shared-VPN member has no address of its own/)).toBeInTheDocument()
})

test('busy disables the preview', () => {
  stubFetch({})
  render(<Held from={{}} busy />)
  expect(screen.getByRole('button', { name: 'Preview network changes' })).toBeDisabled()
})
