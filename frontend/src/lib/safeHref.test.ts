import { expect, test } from 'vitest'
import { safeHref } from './safeHref'

test('http and https URLs pass, normalised', () => {
  expect(safeHref('https://example.com/notes')).toBe('https://example.com/notes')
  expect(safeHref('http://sonarr.lan:8989')).toBe('http://sonarr.lan:8989/')
  expect(safeHref('HTTPS://Example.COM/A?b=1#c')).toBe('https://example.com/A?b=1#c')
  expect(safeHref('  https://example.com/x  ')).toBe('https://example.com/x')
})

test.each([
  'javascript:alert(1)',
  'JaVaScRiPt:alert(1)',
  ' javascript:alert(1)',
  'java\tscript:alert(1)',
  'java\nscript:alert(1)',
  'data:text/html,<script>alert(1)</script>',
  'vbscript:msgbox(1)',
  'file:///etc/passwd',
  'ftp://example.com/x',
  'blob:https://example.com/0000',
])('a %j URL is refused', (u) => {
  expect(safeHref(u)).toBeNull()
})

test('empty, missing and unparsable input is refused', () => {
  expect(safeHref('')).toBeNull()
  expect(safeHref('   ')).toBeNull()
  expect(safeHref(null)).toBeNull()
  expect(safeHref(undefined)).toBeNull()
  expect(safeHref('not a url')).toBeNull()
  expect(safeHref('http://')).toBeNull()
  expect(safeHref('https://exa mple.com')).toBeNull()
})

test('relative input is refused, whatever it would resolve to on this origin', () => {
  expect(safeHref('/apps/sonarr')).toBeNull()
  expect(safeHref('apps/sonarr')).toBeNull()
  expect(safeHref('//example.com/x')).toBeNull()
  expect(safeHref('?q=1')).toBeNull()
  expect(safeHref('#top')).toBeNull()
})
