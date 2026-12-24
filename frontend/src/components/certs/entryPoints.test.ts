import { expect, test } from 'vitest'
import { entryPointMap, entryPointProblem, entryPointsOf, portOf } from './entryPoints'

const web = { http: 80, https: '443' }

test('the map of the API and the rows of the form are the same thing', () => {
  const map = { smtp: 25, imaps: 993 }
  expect(entryPointMap(entryPointsOf(map))).toEqual(map)
  expect(entryPointsOf(undefined)).toEqual([])
})

test.each([['1', 1], [' 65535 ', 65535], ['0', null], ['65536', null], ['2.5', null], ['', null]])('port %j reads as %j', (text, port) => {
  expect(portOf(text)).toBe(port)
})

test.each([
  ['Smtp', '25', /starts with a lower-case letter/],
  ['1st', '25', /starts with a lower-case letter/],
  ['a'.repeat(33), '25', /at most 32/],
  ['web', '25', /used by Traefik itself/],
  ['smtp', 'x', /Enter a port from 1 to 65535 for smtp/],
  ['smtp', '8082', /used by the edge itself/],
  ['smtp', '80', /used by the edge itself/],
  ['smtp', '443', /used by the edge itself/],
])('%s on %s is refused', (name, port, message) => {
  expect(entryPointProblem([{ name, port }], web)).toMatch(message)
})

test('a name or port used twice is refused; a good list has no problem', () => {
  expect(entryPointProblem([{ name: 'a', port: '1025' }, { name: 'a', port: '1026' }], web)).toMatch(/a is in the list twice/)
  expect(entryPointProblem([{ name: 'a', port: '1025' }, { name: 'b', port: '1025' }], web)).toMatch(/1025 is in the list twice/)
  expect(entryPointProblem([{ name: 'a', port: '1025' }, { name: 'b', port: '1026' }], web)).toBeUndefined()
})
