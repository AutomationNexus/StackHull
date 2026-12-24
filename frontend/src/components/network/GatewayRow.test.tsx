import { fireEvent, render, screen } from '@testing-library/react'
import { expect, test, vi } from 'vitest'
import { GatewayRow } from './GatewayRow'

test('a field before the network exists, with its error', () => {
  const onChange = vi.fn()
  render(<GatewayRow label="IPv4 gateway" id="ipv4-gateway" value="" error="not in the subnet" onChange={onChange} />)
  const field = screen.getByRole('textbox', { name: /IPv4 gateway/ })
  expect(field).toBeInvalid()
  expect(screen.getByText('not in the subnet')).toBeVisible()
  fireEvent.change(field, { target: { value: '10.0.0.1' } })
  expect(onChange).toHaveBeenCalledWith('10.0.0.1')
})

test.each([['10.0.0.1', '10.0.0.1'], ['', 'First address of the subnet']])('text with the reason once it is fixed: %j', (value, shown) => {
  render(<GatewayRow label="IPv4 gateway" id="ipv4-gateway" value={value} reason="the network exists" onChange={() => undefined} />)
  expect(screen.queryByRole('textbox')).toBeNull()
  expect(screen.getByText(shown)).toBeVisible()
  expect(screen.getByText('the network exists')).toBeVisible()
})
