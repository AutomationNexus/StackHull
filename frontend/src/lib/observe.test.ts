import { expect, test } from 'vitest'
import { EMPTY_DRAFT, agentOf, awaitsFirstPush, baseUrlError, draftErrors, draftOf, nameError, factText, healthChip, patchOf, shownStatus, STATUS_CHIP, toggleOf, type AgentRow } from './observe'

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

test('a path the URL parser would fold away is still a path, as it is to the server', () => {
  for (const bad of [
    'https://hub.example.com/.', 'https://hub.example.com/./', 'https://hub.example.com/..', 'https://hub.example.com/../',
    'https://hub.example.com/%2e', 'https://hub.example.com/%2E%2e', 'https://hub.example.com/a/..', 'https://hub.example.com//',
    'https://hub.example.com:8443/.', 'https://[2001:db8::1]/.',
  ]) {
    expect(baseUrlError(bad, 'X'), bad).toMatch(/host only/)
  }
  // Nothing, or exactly one slash, may follow the host.
  for (const good of ['https://hub.example.com', 'https://hub.example.com/', 'https://hub.example.com:8443/', 'https://[2001:db8::1]/']) {
    expect(baseUrlError(good, 'X'), good).toBeUndefined()
  }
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

test('each server status has one chip, and only pushing is green', () => {
  expect(STATUS_CHIP.ok).toEqual({ tone: 'ok', text: 'pushing' })
  expect(STATUS_CHIP.stale).toEqual({ tone: 'fail', text: 'silent' })
  expect(STATUS_CHIP.waiting.text).toBe('never pushed')
  expect(STATUS_CHIP['no-token'].text).toBe('no live token')
  expect(STATUS_CHIP.disabled).toEqual({ tone: undefined, text: 'disabled' })
  expect(STATUS_CHIP.pending).toEqual({ tone: undefined, text: 'waiting for first push' })
  expect(Object.entries(STATUS_CHIP).filter(([, c]) => c.tone === 'ok').map(([k]) => k)).toEqual(['ok'])
})

test('the status shown is the server\u2019s, and unknown when the list could not be refreshed', () => {
  for (const status of ['ok', 'stale', 'waiting', 'no-token'] as const) {
    expect(shownStatus(row({ status }), true)).toBe(status)
    expect(shownStatus(row({ status }), false)).toBe('unknown')
  }
  expect(shownStatus(row({ status: 'disabled' }), true)).toBe('disabled')
  // nothing but the server's status decides: a recent push or a stored error changes nothing here
  expect(shownStatus(row({ status: 'disabled', last_push_at: new Date().toISOString() }), true)).toBe('disabled')
  expect(shownStatus(row({ status: 'no-token', live_count: 0, last_push_at: new Date().toISOString() }), true)).toBe('no-token')
})

test('an agent waiting for its first push is pending, also when the list could not be refreshed', () => {
  const waiting = { id: 'a', name: 'A', kind: 'node' as const, site: 's', expected: false, auto_expect: true }
  expect(shownStatus(row({ status: 'pending', agent: waiting }), true)).toBe('pending')
  expect(shownStatus(row({ status: 'pending', agent: waiting }), false)).toBe('pending')
  expect(shownStatus(row({ status: 'ok', agent: waiting }), false)).toBe('pending')
  expect(awaitsFirstPush(waiting)).toBe(true)
  expect(awaitsFirstPush({ ...waiting, auto_expect: false })).toBe(false)
  expect(awaitsFirstPush({ ...waiting, expected: true })).toBe(false)
})

test('the row toggle always clears auto_expect, so the operator\u2019s choice sticks', () => {
  const base = { id: 'a', name: 'A', kind: 'node' as const, site: 's' }
  expect(toggleOf({ ...base, expected: true })).toEqual({ expected: false, auto_expect: false })
  expect(toggleOf({ ...base, expected: false })).toEqual({ expected: true, auto_expect: false })
  // waiting for its first push: the button keeps it quiet for good
  expect(toggleOf({ ...base, expected: false, auto_expect: true })).toEqual({ expected: false, auto_expect: false })
})

test('a disabled agent keeps its neutral look when the list could not be refreshed: that is a setting, not a measurement', () => {
  const off = row({ status: 'disabled', agent: { id: 'a', name: 'A', kind: 'node', site: 's', expected: false } })
  expect(shownStatus(off, false)).toBe('disabled')
  expect(STATUS_CHIP[shownStatus(off, false)].tone).toBeUndefined()
  // switched off in the list that is still on screen, whatever it last measured
  expect(shownStatus(row({ status: 'ok', agent: { id: 'a', name: 'A', kind: 'node', site: 's', expected: false } }), false)).toBe('disabled')
  expect(healthChip(off, false)).toMatchObject({ tone: undefined, text: '—' })
  // an expected agent has no such setting to fall back on
  expect(shownStatus(row({ status: 'ok' }), false)).toBe('unknown')
})

test('health is green only when the server says healthy, and never a guess', () => {
  expect(healthChip(row({ status: 'ok', healthy: true }), true)).toEqual({ tone: 'ok', text: 'healthy' })
  // a site that pushes but whose facts are missing: the hub could not read them
  expect(healthChip(row({ status: 'ok', healthy: false, facts: null }), true)).toEqual({ tone: 'warn', text: 'health unknown' })
  expect(healthChip(row({ status: 'ok', healthy: false, facts: { apps_unhealthy: 2 } }), true)).toEqual({ tone: 'fail', text: '2 unhealthy' })
  for (const status of ['stale', 'waiting', 'no-token', 'disabled'] as const) {
    expect(healthChip(row({ status, healthy: false }), true).tone).not.toBe('ok')
    // an agent that is not pushing has no health to report; its status chip says why
    expect(healthChip(row({ status, healthy: false }), true)).toMatchObject({ tone: undefined, text: '—' })
    expect(healthChip(row({ status, healthy: false }), true).sr).toMatch(/not pushing/)
  }
  // a refreshed-away list is not vouched for, whatever the last answer said
  expect(healthChip(row({ status: 'ok', healthy: true }), false)).toEqual({ tone: 'warn', text: 'health unknown' })
})

test('a fact is shown as it is, and a missing one as a dash; zero is a value', () => {
  expect(factText(0)).toBe('0')
  expect(factText(3)).toBe('3')
  expect(factText('1.10.1')).toBe('1.10.1')
  for (const none of [null, undefined, '']) expect(factText(none)).toBe('\u2014')
})
