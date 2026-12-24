import { expect, test } from 'vitest'
import { probeTargetProblem } from './probeTarget'

test.each(['', '  ', 'example.com:443', 'example.com.:1', 'probe-1.example.com:65535'])('%j is fine', (v) => {
  expect(probeTargetProblem(v)).toBeUndefined()
})

test.each([
  ['example.com', /host name and a port/], ['https://example.com:443', /host name and a port/], ['[2001:db8::1]:443', /host name and a port/],
  ['example.com:0', /1 to 65535/], ['example.com:65536', /1 to 65535/],
  ['192.0.2.1:443', /not an IPv4/], ['1:443', /not an IPv4/], ['0xc0000201:443', /not an IPv4/],
])('%j is refused', (v, why) => {
  expect(probeTargetProblem(v)).toMatch(why)
})
