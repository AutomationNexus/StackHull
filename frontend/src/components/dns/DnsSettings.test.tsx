/* the DNS settings: only what changed is sent, numbers are checked first, and an unread page has no form. */
import { fireEvent, screen } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import { renderInDataRouter } from '../../test/dataRouter'
import { res, sent, sentCount, stubFetch } from '../../test/helpers'
import { DnsSettings } from './DnsSettings'

afterEach(() => vi.unstubAllGlobals())

const saved = { mode: 'review', lan_rewrites: false, ttl: 300, report_address: null, mta_sts_mode: 'testing', caa: true, tlsa: false, write_cap: 20 }
const PUT = 'PUT /api/settings/dns'
const open = (put: unknown = res({})) => {
  const f = stubFetch({ 'GET /api/settings/dns': res(saved), [PUT]: put } as Parameters<typeof stubFetch>[0])
  renderInDataRouter(<DnsSettings />)
  return f
}
const type = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } })
const save = () => fireEvent.click(screen.getByRole('button', { name: 'Save' }))

test('the switch waits for Save and then sends only itself, never the mode', async () => {
  const f = open()
  const box = await screen.findByRole('checkbox', { name: 'LAN rewrites' })
  expect(box).not.toBeChecked()
  fireEvent.click(box)
  expect(sentCount(f, PUT)).toBe(0)
  save()
  expect(await screen.findByText('Saved.')).toBeInTheDocument()
  expect(box).toBeChecked()
  expect(JSON.parse(String(sent(f, PUT)?.body))).toEqual({ lan_rewrites: true })
})

test('after a save the page shows what the server kept', async () => {
  let puts = 0
  stubFetch({ 'GET /api/settings/dns': () => res(puts === 0 ? saved : { ...saved, report_address: 'kept@example.com' }),
    [PUT]: () => { puts++; return res({}) } } as Parameters<typeof stubFetch>[0])
  renderInDataRouter(<DnsSettings />)
  await screen.findByLabelText('Mail report address')
  type('Mail report address', 'Typed@example.com')
  save()
  await vi.waitFor(() => expect(screen.getByLabelText('Mail report address')).toHaveValue('kept@example.com'))
})

test('the advanced settings go out in the types of the API', async () => {
  const f = open()
  await screen.findByLabelText('CAA records')
  type('Record lifetime (TTL)', '600')
  type('Mail report address', ' reports@example.com ')
  type('Mail encryption policy (MTA-STS)', 'enforce')
  type('Most changes in one run', '50')
  fireEvent.click(screen.getByLabelText('CAA records'))
  fireEvent.click(screen.getByLabelText('TLSA records'))
  expect(screen.getByRole('group', { name: 'Unsaved changes' })).toHaveTextContent('Used at the next DNS run.')
  save()
  await screen.findByText('Saved.')
  expect(JSON.parse(String(sent(f, PUT)?.body))).toEqual({
    ttl: 600, report_address: 'reports@example.com', mta_sts_mode: 'enforce', write_cap: 50, caa: false, tlsa: true,
  })
})

test.each([
  ['Record lifetime (TTL)', '59', /from 60 to 86400/],
  ['Record lifetime (TTL)', '1.5', /from 60 to 86400/],
  ['Most changes in one run', '201', /from 1 to 200/],
  ['Most changes in one run', '', /from 1 to 200/],
])('%s refuses %j and sends nothing', async (label, value, message) => {
  const f = open()
  await screen.findByLabelText(label)
  type(label, value)
  save()
  expect(screen.getByLabelText(label)).toHaveAccessibleDescription(message)
  expect(sentCount(f, PUT)).toBe(0)
})

test('a refusal is shown at the field the API names', async () => {
  open(res({ code: 'validation_error', message: 'invalid dns settings',
    detail: { errors: [{ loc: ['body', 'report_address'], msg: 'report_address must look like an address', type: 'value_error' }] } }, 422))
  await screen.findByLabelText('Mail report address')
  type('Mail report address', 'nobody@nowhere')
  save()
  await vi.waitFor(() => expect(screen.getByLabelText('Mail report address')).toHaveAccessibleDescription(/must look like an address/))
  expect(screen.queryByText('Saved.')).toBeNull()
})

test('a failed read says why and shows no form', async () => {
  stubFetch({ 'GET /api/settings/dns': res({ code: 'internal', message: 'dns settings down' }, 500) })
  renderInDataRouter(<DnsSettings />)
  expect(await screen.findByRole('alert')).toHaveTextContent('dns settings down')
  expect(screen.queryByRole('checkbox', { name: 'LAN rewrites' })).toBeNull()
})

test('text that is no mail address is refused in the browser: Advanced opens on the field and nothing is sent', async () => {
  const f = open()
  const field = await screen.findByLabelText('Mail report address')
  const advanced = field.closest('details')!
  type('Mail report address', 'nobody')
  advanced.open = false
  save()
  expect(advanced.open).toBe(true)
  expect(sentCount(f, PUT)).toBe(0)
})
