import { expect, test } from 'vitest'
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
  expect(baseUrlError('ftp://hub.example.com', 'X')).toBe('Use https://.')
  expect(baseUrlError('http://hub.example.com', 'X')).toMatch(/never sent over plain http/)
  expect(baseUrlError('https://u:p@hub.example.com', 'X')).toMatch(/username/)
  expect(baseUrlError('https://hub.example.com/path', 'X')).toMatch(/host only/)
  expect(baseUrlError('hub.example.com', 'X')).toMatch(/https:\/\//)
  expect(draftErrors(draft({ ingestUrl: 'https://hub.example.com/x' }), none).ingestUrl).toMatch(/host only/)
  expect(agentOf(draft({ ingestUrl: ' https://hub.example.com ' })).ingest_url).toBe('https://hub.example.com')
  expect('ingest_url' in agentOf(draft())).toBe(false)
})

test('an edit patch clears an emptied ingest URL and never touches scrapes or probes', () => {
  const p = patchOf(draft({ kind: 'site', site: 'home', ingestUrl: '', expected: false }))
  expect(p).toEqual({ name: 'Proxmox A', kind: 'site', site: 'home', expected: false, ingest_url: null })
  expect(Object.keys(p)).not.toContain('scrape')
  expect(draftOf({ id: 'a', name: 'A', kind: 'node', site: 's', ingest_url: null, expected: true }).ingestUrl).toBe('')
})

const row = (over: Partial<AgentRow> = {}): AgentRow => ({
  agent: { id: 'a', name: 'A', kind: 'node', site: 's', expected: true }, live_count: 1, ...over,
})
const NOW = Date.parse('2026-12-17T12:00:00Z')

test('a receipt is never healthy without a recent accepted push', () => {
  expect(receipt(row({ live_count: 0 }), 180, NOW)).toBe('no-token')
  expect(receipt(row(), 180, NOW)).toBe('never')
  expect(receipt(row({ last_push_at: '2026-12-17T11:59:00Z' }), 180, NOW)).toBe('ok')
  expect(receipt(row({ last_push_at: '2026-12-17T11:56:00Z' }), 180, NOW)).toBe('silent')
  expect(receipt(row({ last_push_at: 'not a date' }), 180, NOW)).toBe('never')
})

test('a rejected push after the last good one outranks the age', () => {
  expect(receipt(row({ last_push_at: '2026-12-17T11:59:30Z', last_error: 'token revoked' }), 180, NOW)).toBe('error')
  expect(receipt(row({ last_error: 'token revoked' }), 180, NOW)).toBe('error')
})
