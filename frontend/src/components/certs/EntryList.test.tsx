import { useState } from 'react'
import { fireEvent, render, screen, within } from '@testing-library/react'
import { expect, test, vi } from 'vitest'
import { checkHost, checkUnicastV4, type Checked } from './addresses'
import { EntryList } from './EntryList'

const onProblem = vi.fn()

function Page({ start = ['192.168.1.20'], check = checkUnicastV4, ...rest }: {
  start?: string[]
  check?: (raw: string) => Checked
  locked?: boolean
  error?: string
}) {
  const [values, setValues] = useState(start)
  return (
    <EntryList label="Panel proxies" id="proxies" noun="panel proxy" placeholder="192.168.1.20" help="Only add addresses you control."
      values={values} check={check} onChange={setValues} onProblem={onProblem} {...rest} />
  )
}
const box = () => screen.getByLabelText('New panel proxy')
const type = (value: string) => fireEvent.change(box(), { target: { value } })
const add = () => fireEvent.click(screen.getByRole('button', { name: 'Add panel proxy' }))
const rows = () => within(screen.getByRole('list', { name: 'Panel proxies' })).getAllByRole('listitem').map((r) => r.textContent)

test('an entry joins the list with Add, with Enter, or when the field is left', () => {
  render(<Page />)
  type(' 10.0.0.5 ')
  add()
  type('10.0.0.6')
  fireEvent.keyDown(box(), { key: 'Enter' })
  type('10.0.0.7')
  fireEvent.blur(box())
  expect(rows()).toEqual(['192.168.1.20Remove', '10.0.0.5Remove', '10.0.0.6Remove', '10.0.0.7Remove'])
  expect(box()).toHaveValue('')
  fireEvent.blur(box()) // leaving the empty field is not a mistake
  expect(screen.queryByRole('alert')).toBeNull()
})

test.each([
  ['not an address', 'router.example.com', /Enter an IPv4 address such as 192\.168\.1\.20/],
  ['an octet above 255', '192.168.1.256', /Enter an IPv4 address/],
  ['a leading zero', '192.168.01.20', /Enter an IPv4 address/],
  ['a short address', '10.0.5', /Enter an IPv4 address/],
  ['an IPv6 address', '2001:db8::1', /Enter an IPv4 address/],
  ['loopback', '127.0.0.1', /Use a unicast address/],
  ['the unspecified address', '0.0.0.0', /Use a unicast address/],
  ['multicast', '224.0.0.1', /Use a unicast address/],
  ['reserved', '255.255.255.255', /Use a unicast address/],
  ['an address already listed', '192.168.1.20', /192\.168\.1\.20 is already in the list/],
])('refuses %s, reports it to the page, and typing again clears it', (_name, value, message) => {
  render(<Page />)
  type(value)
  add()
  expect(screen.getByRole('alert')).toHaveTextContent(message)
  expect(box()).toBeInvalid()
  expect(box()).toHaveAccessibleDescription(message)
  expect(onProblem).toHaveBeenLastCalledWith(expect.stringMatching(message))
  expect(rows()).toHaveLength(1)
  type('10.1.1.1')
  expect(screen.queryByRole('alert')).toBeNull()
  expect(onProblem).toHaveBeenLastCalledWith(null)
})

test('a seventeenth entry is refused', () => {
  render(<Page start={Array.from({ length: 16 }, (_, i) => `10.0.0.${i + 1}`)} />)
  type('10.0.1.1')
  add()
  expect(screen.getByRole('alert')).toHaveTextContent('At most 16 entries.')
  expect(rows()).toHaveLength(16)
})

test('Remove drops one entry, and an empty list says so', () => {
  render(<Page />)
  fireEvent.click(screen.getByRole('button', { name: 'Remove 192.168.1.20' }))
  expect(screen.getByText('No panel proxy is set.')).toBeInTheDocument()
})

test('a host name is lower-cased and loses its trailing dot; a bare name is refused', () => {
  render(<Page start={[]} check={checkHost} />)
  type('Panel.Example.com.')
  add()
  expect(rows()).toEqual(['panel.example.comRemove'])
  type('panel')
  add()
  expect(screen.getByRole('alert')).toHaveTextContent(/fully qualified host name/)
})

test('the message of a refused save marks the field; a locked list can not be changed', () => {
  const { rerender } = render(<Page error="an address is listed twice" />)
  expect(box()).toBeInvalid()
  expect(screen.getByRole('alert')).toHaveTextContent('an address is listed twice')
  rerender(<Page locked />)
  expect(box()).toBeDisabled()
  expect(screen.getByRole('button', { name: 'Add panel proxy' })).toBeDisabled()
  expect(screen.getByRole('button', { name: 'Remove 192.168.1.20' })).toBeDisabled()
})

test('Add with nothing typed says what to enter, but reports no problem to the page', () => {
  render(<Page />)
  onProblem.mockClear()
  add()
  expect(screen.getByRole('alert')).toHaveTextContent(/Enter an IPv4 address/)
  expect(box()).toBeInvalid()
  expect(rows()).toHaveLength(1)
  expect(onProblem.mock.calls.filter(([p]) => p !== null)).toEqual([])
  type('10.1.1.1')
  expect(screen.queryByRole('alert')).toBeNull()
})

const remove = (entry: string) => fireEvent.click(screen.getByRole('button', { name: `Remove ${entry}` }))

test('Remove checks again what is still typed: a wrong entry stays reported', () => {
  render(<Page start={['10.0.0.1', '10.0.0.2']} />)
  type('nope')
  add()
  remove('10.0.0.1')
  expect(screen.getByRole('alert')).toHaveTextContent(/Enter an IPv4 address/)
  expect(onProblem).toHaveBeenLastCalledWith(expect.stringMatching(/Enter an IPv4 address/))
})

test('an entry that fits only after a Remove is not forgotten: it must be added or cleared', () => {
  render(<Page start={['10.0.0.1', '10.0.0.2']} />)
  type('10.0.0.1')
  add()
  remove('10.0.0.1')
  expect(screen.getByRole('alert')).toHaveTextContent('10.0.0.1 is not in the list yet. Add it, or clear the field.')
  expect(onProblem).toHaveBeenLastCalledWith(expect.stringContaining('not in the list yet'))
  add()
  expect(rows()).toEqual(['10.0.0.2Remove', '10.0.0.1Remove'])
  expect(onProblem).toHaveBeenLastCalledWith(null)
})

test('after Remove the focus is on the next Remove button, and on the field when none is left', () => {
  render(<Page start={['10.0.0.1', '10.0.0.2', '10.0.0.3']} />)
  remove('10.0.0.2')
  expect(screen.getByRole('button', { name: 'Remove 10.0.0.3' })).toHaveFocus()
  remove('10.0.0.3')
  expect(screen.getByRole('button', { name: 'Remove 10.0.0.1' })).toHaveFocus()
  remove('10.0.0.1')
  expect(box()).toHaveFocus()
})
