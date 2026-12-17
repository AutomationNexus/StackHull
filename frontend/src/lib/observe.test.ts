import { describe, expect, test } from 'vitest'
import { EMPTY_DRAFT, credentialError, draftErrors, draftOf, needsCredential, targetOf, type Draft, type Target } from './observe'

const draft = (over: Partial<Draft> = {}): Draft => ({ ...EMPTY_DRAFT, id: 'nas', address: 'nas.example.com', ...over })
const none = new Set<string>()

describe('draftErrors', () => {
  test('a minimal node draft is clean', () => {
    expect(draftErrors(draft(), none)).toEqual({})
  })

  test('the id follows the slug rule and cannot repeat another target', () => {
    expect(draftErrors(draft({ id: '' }), none).id).toBeDefined()
    expect(draftErrors(draft({ id: 'a_b' }), none).id).toBeDefined()
    expect(draftErrors(draft({ id: '-a' }), none).id).toBeDefined()
    expect(draftErrors(draft({ id: ' NAS ' }), none)).toEqual({}) // trimmed and lowercased, as the server does
    expect(draftErrors(draft(), new Set(['nas'])).id).toMatch(/already used/)
  })

  test('an address is host or host:port only', () => {
    expect(draftErrors(draft({ address: '' }), none).address).toBeDefined()
    expect(draftErrors(draft({ address: 'https://nas.example.com' }), none).address).toBeDefined()
    expect(draftErrors(draft({ address: 'nas.example.com/metrics' }), none).address).toBeDefined()
    expect(draftErrors(draft({ address: 'nas example.com' }), none).address).toBeDefined()
    expect(draftErrors(draft({ address: '[2001:db8::1]:9100' }), none)).toEqual({})
    expect(draftErrors(draft({ address: '192.168.10.20:9100' }), none)).toEqual({})
  })

  test('labels, name and interval are optional but bounded', () => {
    expect(draftErrors(draft({ host: 'bad host' }), none).host).toBeDefined()
    expect(draftErrors(draft({ role: 'x'.repeat(64) }), none).role).toBeDefined()
    expect(draftErrors(draft({ site: 'node-b' }), none)).toEqual({})
    expect(draftErrors(draft({ name: 'x'.repeat(65) }), none).name).toBeDefined()
    expect(draftErrors(draft({ interval: '14' }), none).interval).toBeDefined()
    expect(draftErrors(draft({ interval: '3601' }), none).interval).toBeDefined()
    expect(draftErrors(draft({ interval: '30.5' }), none).interval).toBeDefined()
    expect(draftErrors(draft({ interval: '15' }), none)).toEqual({})
  })

  test('a node needs a clean metrics path, and a user only for basic auth', () => {
    for (const path of ['metrics', '/a//b', '/a/../b', '/a/./b', '/a b', '/a?x=1']) {
      expect(draftErrors(draft({ metricsPath: path }), none).metricsPath, path).toBeDefined()
    }
    expect(draftErrors(draft({ metricsPath: '/node/nas/metrics' }), none)).toEqual({})
    expect(draftErrors(draft({ auth: 'basic' }), none).authUser).toBeDefined()
    expect(draftErrors(draft({ auth: 'basic', authUser: 'prometheus' }), none)).toEqual({})
    expect(draftErrors(draft({ auth: 'bearer' }), none)).toEqual({})
  })

  test('a Proxmox target needs a user@realm and a token id, and ignores the node fields', () => {
    const pve = draft({ kind: 'pve', metricsPath: 'not a path', auth: 'basic' })
    expect(Object.keys(draftErrors(pve, none)).sort()).toEqual(['pveKeyName', 'pveUser'])
    expect(draftErrors({ ...pve, pveUser: 'monitor', pveKeyName: 'stackhull' }, none).pveUser).toBeDefined()
    expect(draftErrors({ ...pve, pveUser: 'monitor@pve', pveKeyName: '1bad' }, none).pveKeyName).toBeDefined()
    expect(draftErrors({ ...pve, pveUser: 'monitor@pve', pveKeyName: 'stackhull' }, none)).toEqual({})
  })
})

describe('targetOf', () => {
  test('a node sends no Proxmox field and keeps its own', () => {
    const t = targetOf(draft({
      id: ' NAS ', address: ' nas.example.com ', name: ' Storage box ', host: 'nas-01', interval: '30',
      scheme: 'https', tlsVerify: false, auth: 'basic', authUser: 'prometheus', pveUser: 'monitor@pve', verifySsl: false,
    }))
    expect(t).toEqual({
      id: 'nas', kind: 'node', address: 'nas.example.com', name: 'Storage box', enabled: true, alerts: true,
      host: 'nas-01', role: null, site: null, interval_s: 30, scheme: 'https', tls_verify: false, metrics_path: '/metrics',
      auth: 'basic', auth_user: 'prometheus', pve_user: null, pve_key_name: null, verify_ssl: true,
    })
  })

  test('a Proxmox target sends the node defaults, whatever the node fields hold', () => {
    const t = targetOf(draft({
      kind: 'pve', pveUser: 'monitor@pve', pveKeyName: 'stackhull', verifySsl: false,
      scheme: 'https', tlsVerify: false, metricsPath: '/other', auth: 'bearer', authUser: 'x',
    }))
    expect(t).toMatchObject({
      kind: 'pve', scheme: 'http', tls_verify: true, metrics_path: '/metrics', auth: 'none', auth_user: null,
      pve_user: 'monitor@pve', pve_key_name: 'stackhull', verify_ssl: false,
    })
  })

  test('the certificate check only counts on https, and a user only on basic auth', () => {
    expect(targetOf(draft({ scheme: 'http', tlsVerify: false })).tls_verify).toBe(true)
    expect(targetOf(draft({ auth: 'bearer', authUser: 'left over' })).auth_user).toBeNull()
  })

  test('a saved target round-trips through a draft unchanged', () => {
    const saved: Target = {
      id: 'edge', kind: 'node', address: 'edge.example.com:9100', name: null, enabled: false, alerts: false,
      host: null, role: 'edge', site: null, interval_s: 120, scheme: 'https', tls_verify: true,
      metrics_path: '/node/edge/metrics', auth: 'bearer', auth_user: null, pve_user: null, pve_key_name: null, verify_ssl: true,
    }
    expect(targetOf(draftOf(saved))).toEqual(saved)
  })
})

describe('credentialError', () => {
  test('visible ASCII without spaces, 1-512 characters, after trimming a paste', () => {
    expect(credentialError('')).toBeDefined()
    expect(credentialError('   ')).toBeDefined()
    expect(credentialError('two words')).toBeDefined()
    expect(credentialError('tab\there')).toBeDefined()
    expect(credentialError('naïve')).toBeDefined()
    expect(credentialError('x'.repeat(513))).toBeDefined()
    expect(credentialError('x'.repeat(512))).toBeUndefined()
    expect(credentialError(' TEST-value-123\n')).toBeUndefined()
  })
})

describe('needsCredential', () => {
  const base = { kind: 'node', auth: 'none' } as Target
  test('a Proxmox target or any authenticated node needs one', () => {
    expect(needsCredential(base)).toBe(false)
    expect(needsCredential({ ...base, auth: 'basic' })).toBe(true)
    expect(needsCredential({ ...base, auth: 'bearer' })).toBe(true)
    expect(needsCredential({ ...base, kind: 'pve' })).toBe(true)
  })
})
