import { afterEach, expect, test, vi } from 'vitest'
import { noteServerDate, resetServerClock } from '../api/serverClock'
import { EMPTY_DRAFT, agentOf, baseUrlError, draftErrors, draftOf, nameError, patchOf, receipt, type AgentRow } from './observe'

const draft = (over: Partial<typeof EMPTY_DRAFT> = {}) => ({ ...EMPTY_DRAFT, id: 'pve-a', name: 'Proxmox A', ...over })
const none = new Set<string>()

test('a valid draft has no errors and the site label defaults to the id', () => {
  expect(draftErrors(draft(), none)).toEqual({})
  expect(agentOf(draft())).toEqual({ id: 'pve-a', name: 'Proxmox A', kind: 'node', site: 'pve-a', expected: true })
})

test('the id is a lowercase slug and cannot repeat one already registered', () => {
  expect(draftErrors(draft({ id: '' }), none).id).toMatch(/1-32 lowercase/)
  expect(draftErrors(draft({ id: 'PVE_A' }), none).id).toMatch(/1-32 lowercase/)
  expect(draftErrors(draft({ id: '-pve' }), none).id).toMatch(/1-32 lowercase/)
  expect(draftErrors(draft({ id: 'a'.repeat(33) }), none).id).toMatch(/1-32 lowercase/)
  expect(draftErrors(draft(), new Set(['pve-a'])).id).toMatch(/already exists/)
})

test('the name and site follow the server rules', () => {
  expect(nameError('')).toMatch(/needs a name/)
  expect(nameError('x'.repeat(65))).toMatch(/64/)
  expect(nameError('bad\u0007name')).toMatch(/control/)
  expect(nameError('Proxmox A')).toBeUndefined()
  expect(draftErrors(draft({ site: 'Home Lab' }), none).site).toMatch(/1-32 lowercase/)
})

test('an ingest URL is a bare https base, and an empty one is left out of the body', () => {
  expect(baseUrlError('https://hub.example.com', 'X')).toBeUndefined()
  expect(baseUrlError('https://hub.example.com:8443', 'X')).toBeUndefined()
  expect(baseUrlError('', 'A spoke')).toBe('A spoke needs a base URL.')
  expect(baseUrlError('ftp://hub.example.com', 'X')).toMatch(/^Start with https:\/\//)
  expect(baseUrlError('http://hub.example.com', 'X')).toMatch(/never sent over plain http/)
  expect(baseUrlError('https://u:p@hub.example.com', 'X')).toMatch(/username/)
  expect(baseUrlError('https://hub.example.com/path', 'X')).toMatch(/host only/)
  expect(baseUrlError('hub.example.com', 'X')).toMatch(/https:\/\//)
  expect(draftErrors(draft({ ingestUrl: 'https://hub.example.com/x' }), none).ingestUrl).toMatch(/host only/)
  expect(agentOf(draft({ ingestUrl: ' https://hub.example.com ' })).ingest_url).toBe('https://hub.example.com')
  expect('ingest_url' in agentOf(draft())).toBe(false)
})

test('a base URL needs the literal https:// prefix, a real host, and no backslash or whitespace', () => {
  // the browser's URL parser repairs these into addresses the server refuses (or reads another way)
  for (const bad of ['https:\\\\hub.example.com', 'https:/hub.example.com', 'https:hub.example.com', 'https://hub\\.example.com',
    'https://hub .example.com', 'https://hub\texample.com', ' https://hub example.com', '//hub.example.com', 'hub.example.com']) {
    expect(baseUrlError(bad, 'X'), JSON.stringify(bad)).toBeDefined()
  }
  expect(baseUrlError('https://', 'X')).toMatch(/with a host/)
  expect(baseUrlError('https:///path', 'X')).toMatch(/with a host/)
  expect(baseUrlError('https://@hub.example.com', 'X')).toMatch(/username/)
  expect(baseUrlError('https://hub_1.example.com', 'X')).toMatch(/valid host name/)
  expect(baseUrlError('https://hub%2eexample.com', 'X')).toMatch(/valid host name/)
  expect(baseUrlError('https://hub.example.com:99999', 'X')).toMatch(/with a host/)
  expect(baseUrlError('https://hub.example.com?', 'X')).toMatch(/host only/)
  expect(baseUrlError('https://hub.example.com/#', 'X')).toMatch(/host only/)
  expect(baseUrlError('http://hub.example.com', 'X')).toMatch(/never sent over plain http/)
  // what the server takes
  for (const good of ['https://hub.example.com', ' https://hub.example.com/ ', 'https://hub.example.com:8443', 'https://10.0.0.5',
    'https://[2001:db8::1]:8443', 'https://localhost', 'HTTPS://Hub.Example.com']) {
    expect(baseUrlError(good, 'X'), good).toBeUndefined()
  }
})

test('a base URL refuses what the server refuses: control characters, a non-ASCII host and an over-long one', () => {
  for (const ch of ['\u0000', '\u0001', '\t', '\n', '\r', '\u001f', '\u007f']) {
    for (const bad of [`https://hub${ch}.example.com`, `https://hub.example.com/${ch}x`, `https://hub.example.com${ch}x`]) {
      expect(baseUrlError(bad, 'X'), JSON.stringify(bad)).toMatch(/control characters/)
    }
  }
  expect(baseUrlError('https://b\u00fccher.example.com', 'X')).toMatch(/ASCII only/)
  expect(baseUrlError('https://hub.example.com/\u00e9', 'X')).toMatch(/ASCII only/)
  const label = 'a'.repeat(63)
  const long = `${label}.${label}.${label}.${'b'.repeat(61)}` // 253 characters: the most the server takes
  expect(long).toHaveLength(253)
  expect(baseUrlError(`https://${long}`, 'X')).toBeUndefined()
  expect(baseUrlError(`https://${long}c`, 'X')).toMatch(/valid host name/)
  // a hub URL is https only, as the server keeps it for a push token
  expect(baseUrlError('http://hub.example.com', 'A spoke')).toMatch(/never sent over plain http/)
  expect(baseUrlError('HTTP://hub.example.com', 'A spoke')).toMatch(/never sent over plain http/)
})

test('an edit patch clears an emptied ingest URL and never touches scrapes or probes', () => {
  const p = patchOf(draft({ kind: 'site', site: 'home', ingestUrl: '', expected: false }))
  expect(p).toEqual({ name: 'Proxmox A', kind: 'site', site: 'home', expected: false, ingest_url: null })
  expect(Object.keys(p)).not.toContain('scrape')
  expect(draftOf({ id: 'a', name: 'A', kind: 'node', site: 's', ingest_url: null, expected: true }).ingestUrl).toBe('')
})

const row = (over: Partial<AgentRow> = {}): AgentRow => ({
  agent: { id: 'a', name: 'A', kind: 'node', site: 's', expected: true }, live_count: 1, status: 'waiting', healthy: false, ...over,
})
const NOW = Date.parse('2026-12-17T12:00:00Z')

test('a receipt is never healthy without a recent accepted push', () => {
  expect(receipt(row({ live_count: 0 }), 180, NOW)).toBe('no-token')
  expect(receipt(row(), 180, NOW)).toBe('never')
  expect(receipt(row({ last_push_at: '2026-12-17T11:59:00Z' }), 180, NOW)).toBe('ok')
  expect(receipt(row({ last_push_at: '2026-12-17T11:56:00Z' }), 180, NOW)).toBe('silent')
  expect(receipt(row({ last_push_at: 'not a date' }), 180, NOW)).toBe('never')
})

afterEach(() => { resetServerClock(); vi.useRealTimers() })

test('an agent that holds no live token is never healthy, even with a recent push', () => {
  expect(receipt(row({ live_count: 0, last_push_at: '2026-12-17T11:59:50Z' }), 180, NOW)).toBe('no-token')
  expect(receipt(row({ live_count: 0, last_push_at: null }), 180, NOW)).toBe('no-token')
})

test('a push dated ahead of the server clock has no age to judge: unknown, never ok', () => {
  expect(receipt(row({ last_push_at: '2026-12-17T12:00:30Z' }), 180, NOW)).toBe('ok') // small skew is tolerated
  expect(receipt(row({ last_push_at: '2026-12-17T12:05:00Z' }), 180, NOW)).toBe('unknown')
})

test('ages are measured on the server clock, so a browser clock that is minutes off changes nothing', () => {
  vi.useFakeTimers()
  const push = '2026-12-17T11:59:00Z' // one minute before the server's now (12:00:00)
  vi.setSystemTime(new Date('2026-12-17T11:50:00Z')) // the browser is ten minutes behind
  expect(receipt(row({ last_push_at: push }), 180)).toBe('unknown') // alone it would call a 1-minute-old push future-dated
  noteServerDate(() => 'Thu, 17 Dec 2026 12:00:00 GMT')
  expect(receipt(row({ last_push_at: push }), 180)).toBe('ok')
  vi.setSystemTime(new Date('2026-12-17T12:10:00Z')) // ten minutes later on the same skew: the server says 12:20
  expect(receipt(row({ last_push_at: push }), 180)).toBe('silent')
  vi.setSystemTime(new Date('2026-12-17T12:20:00Z')) // a browser clock ahead of the server flags nothing early
  noteServerDate(() => 'Thu, 17 Dec 2026 12:00:00 GMT')
  expect(receipt(row({ last_push_at: '2026-12-17T11:58:30Z' }), 180)).toBe('ok')
})

test('a rejected push after the last good one outranks the age', () => {
  expect(receipt(row({ last_push_at: '2026-12-17T11:59:30Z', last_error: 'token revoked' }), 180, NOW)).toBe('error')
  expect(receipt(row({ last_error: 'token revoked' }), 180, NOW)).toBe('error')
})
