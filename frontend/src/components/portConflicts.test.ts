import { expect, test } from 'vitest'
import { conflictLine, readConflicts, type PortConflict } from './portConflicts'

const base = (over: Partial<PortConflict> = {}): PortConflict => ({
  container: 'main', container_port: 80, proto: 'tcp', host_port: 8080, family: 'v4', host_ip: '0.0.0.0',
  kind: 'app', holder: 'qbittorrent', message: '8080/tcp is already assigned to qbittorrent',
  resolution: 'moved', move_to: 8081, next_free: null, ...over,
})

test('readConflicts keeps the promised shape and drops anything else', () => {
  const raw = [
    base(),
    { ...base(), resolution: 'maybe' },
    { ...base(), message: null },
    { ...base(), host_port: 'nope' },
    null,
  ]
  expect(readConflicts(raw)).toEqual([base()])
  expect(readConflicts(undefined)).toEqual([])
  expect(readConflicts({ not: 'a list' })).toEqual([])
})

test('a moved clash says where the install puts it, as a note', () => {
  expect(conflictLine(base())).toEqual({
    text: '8080/tcp is already assigned to qbittorrent; the install will move it to 8081.',
    tone: 'note',
  })
})

test('a blocked clash says why it stops, with the next free port as the hint, as a warning', () => {
  expect(conflictLine(base({ resolution: 'blocked', move_to: null, next_free: 9001 }))).toEqual({
    text: '8080/tcp is already assigned to qbittorrent; the next free port is 9001. The install stops there until it is free.',
    tone: 'warn',
  })
})

test('a blocked clash with no suggestion drops the hint rather than printing a dash', () => {
  expect(conflictLine(base({ resolution: 'blocked', move_to: null, next_free: null })).text)
    .toBe('8080/tcp is already assigned to qbittorrent. The install stops there until it is free.')
})
