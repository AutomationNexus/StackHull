import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { res, sent, stubFetch } from '../../test/helpers'
import { VpnTargetCheck } from './VpnTargetCheck'

const show = async (disabled = false) => {
  const onStarted = vi.fn()
  render(<VpnTargetCheck disabled={disabled} onStarted={onStarted} />)
  await userEvent.click(screen.getByText('Check for leaks with your own test address'))
  return onStarted
}
const field = () => screen.getByRole('textbox', { name: /Test address/ })
const button = () => screen.getByRole('button', { name: 'Check with this address' })

beforeEach(() => { document.cookie = 'hull_csrf=tok' })
afterEach(() => vi.unstubAllGlobals())

test('the address goes with the check', async () => {
  const f = stubFetch({ 'POST /api/vpn/verify': res({ job_id: 3 }, 202) })
  const onStarted = await show()
  expect(button()).toBeDisabled()
  await userEvent.type(field(), ' example.com:443 {Enter}')
  await waitFor(() => expect(onStarted).toHaveBeenCalledWith(3))
  expect(JSON.parse(sent(f, 'POST /api/vpn/verify')!.body as string)).toEqual({ target: 'example.com:443' })
})

test.each([['example.com', /a host and a port/], ['example.com:70000', /1 to 65535/]])('%s is stopped here, with the focus on the field', async (typed, why) => {
  const f = stubFetch({})
  await show()
  await userEvent.type(field(), typed)
  await userEvent.click(button())
  expect(screen.getByText(why)).toBeVisible()
  expect(field()).toHaveFocus()
  expect(sent(f, 'POST /api/vpn/verify')).toBeUndefined()
  await userEvent.type(field(), '0')
  expect(screen.queryByText(why)).toBeNull()
})

test('a refusal is shown', async () => {
  stubFetch({ 'POST /api/vpn/verify': res({ code: 'conflict', message: 'the tunnel is not running' }, 409) })
  const onStarted = await show()
  await userEvent.type(field(), 'example.com:443')
  await userEvent.click(button())
  expect(await screen.findByRole('alert')).toHaveTextContent('the tunnel is not running')
  expect(onStarted).not.toHaveBeenCalled()
})

test('off while the tunnel is down or a job runs', async () => {
  await show(true)
  await userEvent.type(field(), 'example.com:443')
  expect(button()).toBeDisabled()
})
