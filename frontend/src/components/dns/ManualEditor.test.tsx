/* manual rows: the empty state, the row's composed value, the IPv6 preview, and a save that posts the
   trimmed body (blank optional fields as null). */
import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import type { Schemas } from '../../api/client'
import { res, sent, stubFetch } from '../../test/helpers'
import { ManualEditor } from './ManualEditor'

const row = (over: Record<string, unknown> = {}) => ({
  id: 1, name: 'www', kind: 'host', v6_suffix: '::10', v4_mode: 'fixed', v4_fixed: '198.51.100.7',
  lan_addr: '192.168.1.20', value: null, priority: null, enabled: true, ...over,
} as unknown as Schemas['DnsManualOut'])

afterEach(() => vi.unstubAllGlobals())

test('the empty list says no manual records and offers the form', async () => {
  stubFetch({ 'GET /api/dns/manual': res([]) })
  render(<ManualEditor hostV6="2001:db8::1" onChanged={vi.fn()} />)
  expect(await screen.findByText('No manual records.')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Add manual record' }))
  expect(screen.getByRole('form', { name: 'Add manual record' })).toBeInTheDocument()
})

test('a host row shows its suffix, IPv4 and LAN address, and Remove sends DELETE then reloads', async () => {
  let n = 0
  const f = stubFetch({
    'GET /api/dns/manual': () => res(++n === 1 ? [row()] : []),
    'DELETE /api/dns/manual/1': res({}),
  })
  const onChanged = vi.fn()
  render(<ManualEditor hostV6="2001:db8::1" onChanged={onChanged} />)
  expect(await screen.findByRole('table', { name: 'Manual records' })).toHaveTextContent('::10, v4 198.51.100.7, lan 192.168.1.20')
  fireEvent.click(screen.getByRole('button', { name: 'Remove www' }))
  expect(screen.getByRole('dialog', { name: 'Remove www?' })).toHaveTextContent(/takes this name out of the DNS plan/)
  expect(sent(f, 'DELETE /api/dns/manual/1')).toBeUndefined()
  fireEvent.click(screen.getByRole('button', { name: 'Remove record' }))
  await vi.waitFor(() => expect(onChanged).toHaveBeenCalledTimes(1))
  expect(sent(f, 'DELETE /api/dns/manual/1')).toBeDefined()
  expect(await screen.findByText('No manual records.')).toBeInTheDocument()
})

test('a new host row previews the address and posts the trimmed body with blanks as null', async () => {
  const f = stubFetch({ 'GET /api/dns/manual': res([]), 'POST /api/dns/manual': res(row()) })
  render(<ManualEditor hostV6="2001:db8::1" onChanged={vi.fn()} />)
  await screen.findByText('No manual records.')
  fireEvent.click(screen.getByRole('button', { name: 'Add manual record' }))
  fireEvent.change(screen.getByLabelText('Name'), { target: { value: '  www  ' } })
  fireEvent.change(screen.getByLabelText('IPv6 suffix'), { target: { value: '::10' } })
  expect(screen.getByRole('status')).toHaveTextContent('AAAA 2001:db8::10')
  fireEvent.click(screen.getByRole('button', { name: 'Save' }))
  await vi.waitFor(() => expect(sent(f, 'POST /api/dns/manual')).toBeDefined())
  expect(JSON.parse(String(sent(f, 'POST /api/dns/manual')?.body))).toEqual({
    name: 'www', kind: 'host', v6_suffix: '::10', v4_mode: 'none', v4_fixed: null, lan_addr: null,
    value: null, priority: null, enabled: true,
  })
})

test('a field error is tied to that field instead of a banner', async () => {
  stubFetch({
    'GET /api/dns/manual': res([]),
    'POST /api/dns/manual': res({ code: 'validation', message: 'bad', detail: { errors: [{ loc: ['body', 'name'], msg: 'Already used' }] } }, 422),
  })
  render(<ManualEditor hostV6={null} onChanged={vi.fn()} />)
  await screen.findByText('No manual records.')
  fireEvent.click(screen.getByRole('button', { name: 'Add manual record' }))
  fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'www' } })
  fireEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Already used')
  expect(screen.getByLabelText('Name')).toHaveAttribute('aria-invalid', 'true')
})

test('each kind shows only its own fields, and a priority of another kind is not sent', async () => {
  const f = stubFetch({ 'GET /api/dns/manual': res([]), 'POST /api/dns/manual': res(row()) })
  render(<ManualEditor hostV6={null} onChanged={vi.fn()} />)
  fireEvent.click(await screen.findByRole('button', { name: 'Add manual record' }))
  const kind = (value: string) => fireEvent.change(screen.getByLabelText('Kind'), { target: { value } })
  expect(screen.queryByLabelText('Value')).toBeNull()
  expect(screen.queryByLabelText('Priority')).toBeNull()
  kind('mx')
  expect(screen.queryByLabelText('IPv6 suffix')).toBeNull()
  fireEvent.change(screen.getByLabelText('Priority'), { target: { value: '10' } })
  kind('txt')
  expect(screen.queryByLabelText('Priority')).toBeNull()
  fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'note' } })
  fireEvent.change(screen.getByLabelText('Value'), { target: { value: 'hello' } })
  fireEvent.click(screen.getByRole('button', { name: 'Save' }))
  await vi.waitFor(() => expect(sent(f, 'POST /api/dns/manual')).toBeDefined())
  expect(JSON.parse(String(sent(f, 'POST /api/dns/manual')?.body))).toMatchObject({ kind: 'txt', value: 'hello', priority: null })
})

test('a refused removal keeps the question open with the reason', async () => {
  stubFetch({ 'GET /api/dns/manual': res([row()]), 'DELETE /api/dns/manual/1': res({ code: 'internal', message: 'the database is locked' }, 500) })
  const onChanged = vi.fn()
  render(<ManualEditor hostV6={null} onChanged={onChanged} />)
  fireEvent.click(await screen.findByRole('button', { name: 'Remove www' }))
  fireEvent.click(screen.getByRole('button', { name: 'Remove record' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('the database is locked')
  expect(screen.getByRole('dialog', { name: 'Remove www?' })).toBeInTheDocument()
  expect(onChanged).not.toHaveBeenCalled()
})
