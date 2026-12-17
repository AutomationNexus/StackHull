import type { Schemas } from '../api/client'
import { SITE_ID, siteNameError } from './federation'

export type Target = Schemas['ObserveTarget']
export type Kind = Target['kind']

/** The port a target address gets when it names none; the server adds it, so the form only tells the operator. */
export const DEFAULT_PORT: Record<Kind, number> = { node: 9100, pve: 8006 }

export const KIND_LABEL: Record<Kind, string> = { node: 'Node exporter', pve: 'Proxmox VE' }

/** One form's worth of a target: text stays text until it is sent, so a half-typed number is never lost. */
export interface Draft {
  id: string
  kind: Kind
  address: string
  name: string
  enabled: boolean
  alerts: boolean
  host: string
  role: string
  site: string
  interval: string
  scheme: Target['scheme']
  tlsVerify: boolean
  metricsPath: string
  auth: Target['auth']
  authUser: string
  pveUser: string
  pveKeyName: string
  verifySsl: boolean
}

export const EMPTY_DRAFT: Draft = {
  id: '', kind: 'node', address: '', name: '', enabled: true, alerts: true, host: '', role: '', site: '', interval: '',
  scheme: 'http', tlsVerify: true, metricsPath: '/metrics', auth: 'none', authUser: '',
  pveUser: '', pveKeyName: '', verifySsl: true,
}

export function draftOf(t: Target): Draft {
  return {
    id: t.id, kind: t.kind, address: t.address, name: t.name ?? '', enabled: t.enabled, alerts: t.alerts,
    host: t.host ?? '', role: t.role ?? '', site: t.site ?? '', interval: t.interval_s == null ? '' : String(t.interval_s),
    scheme: t.scheme, tlsVerify: t.tls_verify, metricsPath: t.metrics_path, auth: t.auth, authUser: t.auth_user ?? '',
    pveUser: t.pve_user ?? '', pveKeyName: t.pve_key_name ?? '', verifySsl: t.verify_ssl,
  }
}

const orNull = (text: string) => text.trim() || null

/**
 * The target a draft stands for. The server refuses the other kind's fields at anything but their defaults,
 * so a node sends no Proxmox fields and a Proxmox target none of the node's: switching kind never carries
 * a stale value across.
 */
export function targetOf(d: Draft): Target {
  const common = {
    id: d.id.trim().toLowerCase(), kind: d.kind, address: d.address.trim(), name: orNull(d.name),
    enabled: d.enabled, alerts: d.alerts, host: orNull(d.host), role: orNull(d.role), site: orNull(d.site),
    interval_s: d.interval.trim() ? Number(d.interval) : null,
  }
  if (d.kind === 'pve') {
    return {
      ...common, scheme: 'http', tls_verify: true, metrics_path: '/metrics', auth: 'none', auth_user: null,
      pve_user: d.pveUser.trim(), pve_key_name: d.pveKeyName.trim(), verify_ssl: d.verifySsl,
    }
  }
  return {
    ...common, scheme: d.scheme, tls_verify: d.scheme === 'https' ? d.tlsVerify : true,
    metrics_path: d.metricsPath.trim(), auth: d.auth, auth_user: d.auth === 'basic' ? d.authUser.trim() : null,
    pve_user: null, pve_key_name: null, verify_ssl: true,
  }
}

const LABEL = /^[A-Za-z0-9._-]{1,63}$/
const PATH = /^\/[A-Za-z0-9._~/-]{0,255}$/
const USER = /^[A-Za-z0-9._@-]{1,64}$/
const PVE_USER = /^[A-Za-z0-9._-]{1,64}@[A-Za-z][A-Za-z0-9._-]{0,31}$/
const PVE_TOKEN = /^[A-Za-z][A-Za-z0-9._-]{1,63}$/
const CREDENTIAL = /^[!-~]{1,512}$/

const LABEL_MESSAGE = 'Use 1-63 letters, digits, dots, underscores or hyphens.'

/**
 * The same rules the server enforces, per field, so a typo is named on its field before the request. The server
 * stays the authority (it also checks the address): its own message is shown for what this does not catch.
 * `taken` holds the ids that cannot be reused; leave it empty when editing a saved target.
 */
export function draftErrors(d: Draft, taken: ReadonlySet<string>): Record<string, string> {
  const out: Record<string, string> = {}
  const id = d.id.trim().toLowerCase()
  if (!SITE_ID.test(id)) out.id = 'Use 1-32 lowercase letters, digits or interior hyphens.'
  else if (taken.has(id)) out.id = 'That id is already used by another target.'

  const address = d.address.trim()
  if (!address) out.address = 'Enter the host name or address.'
  else if (/\s/.test(address) || address.includes('/')) {
    out.address = 'Use host or host:port only: no http://, path or spaces.'
  }

  if (d.name.trim()) {
    const name = siteNameError(d.name)
    if (name) out.name = name
  }
  for (const [key, value] of [['host', d.host], ['role', d.role], ['site', d.site]] as const) {
    if (value.trim() && !LABEL.test(value.trim())) out[key] = LABEL_MESSAGE
  }
  if (d.interval.trim()) {
    const seconds = Number(d.interval)
    if (!Number.isInteger(seconds) || seconds < 15 || seconds > 3600) out.interval = 'Between 15 and 3600 seconds.'
  }

  if (d.kind === 'node') {
    const path = d.metricsPath.trim()
    if (!PATH.test(path) || path.includes('//') || `${path}/`.includes('/../') || `${path}/`.includes('/./')) {
      out.metricsPath = 'Start with / and use letters, digits and . _ ~ / - only.'
    }
    if (d.auth === 'basic' && !USER.test(d.authUser.trim())) {
      out.authUser = 'Use 1-64 letters, digits or . _ @ -.'
    }
  } else {
    if (!PVE_USER.test(d.pveUser.trim())) out.pveUser = 'Use a Proxmox user id such as monitor@pve.'
    if (!PVE_TOKEN.test(d.pveKeyName.trim())) {
      out.pveKeyName = 'Use a letter, then letters, digits or . _ - (2-64 characters).'
    }
  }
  return out
}

/** The rule for a stored credential: visible ASCII without spaces, after trimming a paste. */
export function credentialError(value: string): string | undefined {
  const text = value.trim()
  if (!text) return 'Enter the credential.'
  if (text.length > 512) return 'At most 512 characters.'
  if (!CREDENTIAL.test(text)) return 'Use visible ASCII characters without spaces.'
  return undefined
}

/** Whether a target is scraped with a credential at all (a Proxmox API token, or basic or bearer auth). */
export const needsCredential = (t: Target) => t.kind === 'pve' || t.auth !== 'none'
