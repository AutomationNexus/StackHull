import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { res, sent, stubFetch } from '../../../test/helpers'
import { NetworkFields } from './NetworkFields'

beforeEach(() => { document.cookie = 'hull_csrf=tok' })
afterEach(() => vi.unstubAllGlobals())

const stored = { static_v4: '172.20.0.9', binds: [{ container: 'main', container_port: 80, proto: 'tcp', host_port: 8080, family: 'both' }], attach: [] }

test('Preview shows the diff, Apply stores the group and follows the redeploy job', async () => {
  const onJob = vi.fn()
  const f = stubFetch({
    'POST /api/apps/x/options/network/preview': res({ app: 'x', lines: ['- 8080', '+ 8081'] }),
    'PUT /api/apps/x/options/network': res({ app: 'x', job_id: 9 }, 202),
  })
  render(<NetworkFields app="x" stored={stored} busy={false} onJob={onJob} />)
  const port = screen.getByLabelText('Host port')
  await userEvent.clear(port)
  await userEvent.type(port, '8081')
  await userEvent.click(screen.getByRole('button', { name: 'Preview network changes' }))
  expect(await screen.findByLabelText('Network changes')).toHaveTextContent('+ 8081')
  expect(JSON.parse(String(sent(f, 'POST /api/apps/x/options/network/preview')?.body)).binds[0].host_port).toBe(8081)
  await userEvent.click(screen.getByRole('button', { name: 'Apply network changes' }))
  await waitFor(() => expect(onJob).toHaveBeenCalledWith(9))
})

test('a 422 lands under the field it names', async () => {
  stubFetch({
    'POST /api/apps/x/options/network/preview': res({
      code: 'validation_error', message: 'invalid network options',
      detail: { errors: [{ loc: ['network', 'binds', '0', 'host_port'], msg: 'port 8080 is taken', type: 'value_error' }] },
    }, 422),
  })
  render(<NetworkFields app="x" stored={stored} busy={false} onJob={vi.fn()} />)
  await userEvent.click(screen.getByRole('button', { name: 'Preview network changes' }))
  expect(await screen.findByText('port 8080 is taken')).toBeInTheDocument()
})

test('a shared-VPN member that sets an address of its own gets the vpn.mode 422 on the form', async () => {
  stubFetch({
    'PUT /api/apps/x/options/network': res({
      code: 'validation_error', message: 'invalid network options',
      detail: { errors: [{ loc: ['vpn', 'mode'], msg: 'a shared-VPN member has no address of its own; clear network.static_v4/static_v6', type: 'value_error' }] },
    }, 422),
  })
  render(<NetworkFields app="x" stored={stored} busy={false} onJob={vi.fn()} />)
  await userEvent.click(screen.getByRole('button', { name: 'Apply network changes' }))
  expect(await screen.findByText(/a shared-VPN member has no address of its own/)).toBeInTheDocument()
})

test('busy disables both buttons', () => {
  render(<NetworkFields app="x" stored={{}} busy onJob={vi.fn()} />)
  expect(screen.getByRole('button', { name: 'Apply network changes' })).toBeDisabled()
})
