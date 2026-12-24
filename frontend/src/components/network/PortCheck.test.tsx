import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { res, sent, stubFetch } from '../../test/helpers'
import { PortCheck } from './PortCheck'

beforeEach(() => { document.cookie = 'hull_csrf=tok' })
afterEach(() => vi.unstubAllGlobals())

test('a free port reads as free; the request names the port, the protocol and the IP version', async () => {
  const f = stubFetch({ 'POST /api/network/ports/check': res({ conflicts: [], suggestion: null }) })
  render(<PortCheck />)
  expect(screen.getByRole('button', { name: 'Check port', hidden: true })).toBeDisabled()
  await userEvent.click(screen.getByText('Check a port'))
  await userEvent.type(screen.getByLabelText('Port'), '8989')
  await userEvent.selectOptions(screen.getByLabelText('Protocol'), 'udp')
  await userEvent.selectOptions(screen.getByLabelText('IP version'), 'v4')
  await userEvent.click(screen.getByRole('button', { name: 'Check port' }))
  expect(await screen.findByText('Port 8989 is free.')).toBeInTheDocument()
  expect(JSON.parse(String(sent(f, 'POST /api/network/ports/check')?.body))).toEqual({ port: 8989, proto: 'udp', family: 'v4' })
})

test('a used port names what holds it and the next free one; a new number clears the old answer', async () => {
  stubFetch({ 'POST /api/network/ports/check': res({ conflicts: ['sonarr has 8989/tcp'], suggestion: 8990 }) })
  render(<PortCheck />)
  await userEvent.click(screen.getByText('Check a port'))
  await userEvent.type(screen.getByLabelText('Port'), '8989')
  await userEvent.click(screen.getByRole('button', { name: 'Check port' }))
  expect(await screen.findByText(/Port 8989 is in use: sonarr has 8989\/tcp\. Port 8990 is free\./)).toBeInTheDocument()
  await userEvent.type(screen.getByLabelText('Port'), '1')
  expect(screen.queryByText(/is in use/)).toBeNull()
})

test('a refusal is an alert in the server\'s words', async () => {
  stubFetch({ 'POST /api/network/ports/check': res({ code: 'conflict', message: 'the port table is busy' }, 409) })
  render(<PortCheck />)
  await userEvent.click(screen.getByText('Check a port'))
  await userEvent.type(screen.getByLabelText('Port'), '53')
  await userEvent.click(screen.getByRole('button', { name: 'Check port' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('the port table is busy')
})
