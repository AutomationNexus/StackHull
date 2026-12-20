/* The shared address check of the panel proxy list and the remote access card, and how a refusal's messages are read. */
import { expect, test } from 'vitest'
import { ApiError } from '../../api/client'
import { checkUnicastV4, refusals } from './addresses'

test('a unicast IPv4 address is accepted and trimmed', () => {
  expect(checkUnicastV4(' 192.168.1.20 ')).toEqual({ value: '192.168.1.20' })
  expect(checkUnicastV4('203.0.113.7')).toEqual({ value: '203.0.113.7' })
})

test.each(['', 'host.example.com', '192.168.1.256', '192.168.01.20', '10.0.5', '2001:db8::1'])('%j is not an address', (raw) => {
  expect(checkUnicastV4(raw)).toEqual({ error: 'Enter an IPv4 address such as 192.168.1.20.' })
})

test.each(['0.1.2.3', '127.0.0.1', '224.0.0.1', '255.255.255.255'])('%s is not a unicast address', (raw) => {
  expect(checkUnicastV4(raw)).toEqual({ error: 'Use a unicast address: not loopback, 0.0.0.0/8, multicast or reserved.' })
})

test("a refusal's messages lose pydantic's prefix and are listed once each", () => {
  const e = new ApiError(422, 'validation_error', 'invalid', {
    errors: [
      { loc: [], msg: 'Value error, one thing', type: 'value_error' },
      { loc: ['a'], msg: 'one thing', type: 'value_error' },
      { loc: ['b'], msg: 'another', type: 'value_error' },
    ],
  })
  expect(refusals(e)).toEqual(['one thing', 'another'])
  expect(refusals(new Error('nope'))).toEqual([])
})
