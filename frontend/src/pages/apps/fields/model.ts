import { ApiError, type Schemas } from '../../../api/client'

/** `PUT /options` 422s as `{ "vpn.provider": [msg] }`: the `loc` items joined with dots. */
export type Errors = Record<string, string[]>
export type Row = Record<string, unknown>

export function fieldErrors(e: unknown): Errors {
  const out: Errors = {}
  const list = e instanceof ApiError ? (e.detail?.errors as { loc: unknown[]; msg: string }[] | undefined) : undefined
  for (const x of list ?? []) (out[x.loc.map(String).join('.')] ??= []).push(x.msg)
  return out
}

export const message = (e: unknown) => (e instanceof ApiError ? e.message : 'Request failed')

/** The `acknowledge` key that confirms every LAN subnet of the group (the server re-checks the merged list). */
export const LAN_ACK = ['vpn.lan_subnets'] as const

/**
 * The `vpn.lan_subnets[<i>]` paths of a 409 `guardrail_confirmation_required` that asks to confirm a LAN subnet,,
 * or null for any other failure: only this exact refusal is a question, every other error stays an error.
 * A refusal that names no subnet has nothing to confirm, so it stays an error too.
 */
export function lanConfirmOf(e: unknown): string[] | null {
  const paths = e instanceof ApiError && e.status === 409 && e.code === 'guardrail_confirmation_required' ? e.detail?.lan_subnets : undefined
  return Array.isArray(paths) && paths.length > 0 ? paths.map(String) : null
}

export const words = (s: string) => s.split(/[\s,]+/).filter(Boolean)
export const text = (v: unknown) => (typeof v === 'string' ? v : '')
export const strings = (v: unknown): string[] => (Array.isArray(v) ? v.map(String) : [])

export interface Auth { mode: string; allowed: string[]; bypass_paths: string[] }
export interface Exposure { mode: string; allowed: string[]; url: string }
export const authOf = (a: Row): Auth => ({ mode: text(a.mode), allowed: strings(a.allowed), bypass_paths: strings(a.bypass_paths) })
export const exposureOf = (e: Row): Exposure => ({ mode: text(e.mode), allowed: strings(e.allowed), url: text(e.url) })

export const VPN_TEXT = ['provider', 'endpoint_host', 'endpoint_ip', 'endpoint_port', 'server_public_key'] as const
export const VPN_LISTS = ['server_countries', 'server_cities', 'server_hostnames', 'lan_subnets', 'wireguard_addresses'] as const
export const VPN_CREDS = {
  wireguard: ['wireguard_private_key', 'wireguard_preshared_key'],
  openvpn: ['openvpn_user', 'openvpn_password'],
} as const

/** The VPN draft: `enabled` is the per-app toggle; the rest is the shared tunnel's form (`PUT /api/vpn`). */
export interface VpnDraft {
  enabled: boolean; type: string; f: Record<string, string>; creds: Record<string, string>
  /** The shared tunnel's optional provider port forwarding; never part of a per-app `vpnOut`. */
  port_forwarding: boolean
}

export function vpnFrom(stored: Row | undefined): VpnDraft {
  const s = stored ?? {}
  const f: Record<string, string> = {}
  for (const k of VPN_TEXT) f[k] = s[k] == null ? '' : String(s[k])
  for (const k of VPN_LISTS) f[k] = strings(s[k]).join(', ')
  f.endpoint_family = text(s.endpoint_family) || 'auto'
  return { enabled: s.enabled === true, type: text(s.type), f, creds: {}, port_forwarding: s.port_forwarding === true }
}

/** The per-app `vpn` group of a `PUT`: the toggle and, while on, its LAN ranges; `legacy_own` is never sent back. */
export function vpnOut(d: VpnDraft): Row {
  return d.enabled ? { enabled: true, lan_subnets: words(d.f.lan_subnets) } : { enabled: false }
}

/**
 * What a VPN changes on purpose, shown under the VPN choice while it is enabled. The Plex line is the
 * `vpn.notes` doctor check's `PLEX_NOTE` without its host (no API field carries it); the port line names the
 * published host ports other than the web UI, which take no inbound connection without provider port forwarding.
 */
export const PLEX_VPN_NOTE = 'plex is behind the VPN: "not reachable" on its Remote Access page is expected'

export function vpnNotes(app: string, binds: readonly { container: string; container_port: number; proto: string }[] = [],
  exposure?: Exposure): string[] {
  let web: number | null = null // a lan app publishes its web port under the same number (its exposure URL)
  if (exposure?.mode === 'lan') { try { web = Number(new URL(exposure.url).port) || null } catch { web = null } }
  const held = [...new Set(binds.filter((b) => b.container === 'main' && b.container_port !== web)
    .map((b) => `${b.container_port}/${b.proto}`))]
  return [
    ...(app === 'plex' ? [PLEX_VPN_NOTE] : []),
    ...(held.length > 0 ? [`Behind the VPN, ${held.join(', ')} take no incoming internet connections unless the VPN provider forwards a port.`] : []),
  ]
}

/**
 * The tunnel part of a `PUT`, the whole body of `PUT /api/vpn` (`enabled` is per app, on its own Settings tab).
 * `port_forwarding` rides only when it differs from `stored` (an absent key is false): the server marks a group dirty
 * when a sent key is not equal to its stored one, and a group saved before the toggle has no key, so an untouched `false`
 * would read as a change and raise a redeploy nobody asked for.
 */
export function tunnelOut(d: VpnDraft, stored?: Row): Row {
  const out: Row = { type: d.type || null }
  if (d.port_forwarding !== (stored?.port_forwarding === true)) out.port_forwarding = d.port_forwarding
  for (const k of VPN_TEXT) {
    const v = d.f[k].trim()
    out[k] = v === '' ? null : k === 'endpoint_port' ? Number(v) : v
  }
  for (const k of VPN_LISTS) out[k] = words(d.f[k])
  // the family only picks an address of the host; `auto` is the default, so it is sent as null
  const family = d.f.endpoint_family ?? 'auto'
  out.endpoint_family = d.f.endpoint_host.trim() !== '' && family !== 'auto' ? family : null
  for (const [k, v] of Object.entries(d.creds)) if (v.trim() !== '') out[k] = v.trim()
  return out
}

export type Spec = Schemas['SettingOut']
/** A setting's draft: text for the controls, a boolean for a toggle, null = back to the default. */
export type Draft = Record<string, string | boolean | null>
/** An extra variable row; a secret row with `value === undefined` keeps the stored value. */
export interface Extra {
  name: string
  secret: boolean
  value?: string
  /** The row belongs to a secret the pack declares: it has a field of its own and is not in the free-form list. */
  declared?: true
}
export type DeclaredSecret = Schemas['ExtraSecretOut']

export const draftFrom = (specs: Spec[], stored: Row | undefined): Draft =>
  Object.fromEntries(specs.map((s) => [s.key, stored && s.key in stored ? (s.type === 'bool' ? stored[s.key] === true : String(stored[s.key])) : null]))

export const extraFrom = (stored: unknown, secrets: DeclaredSecret[] = []): Extra[] =>
  (Array.isArray(stored) ? stored : []).flatMap((e: { name: string; secret: boolean; value: unknown }): Extra[] => {
    const own = secrets.find((s) => s.env === e.name)
    if (own) return own.set ? [{ name: e.name, secret: true, declared: true }] : [] // a name without a value is "not set"
    return [e.secret ? { name: e.name, secret: true } : { name: e.name, secret: false, value: String(e.value ?? '') }]
  })

/** The whole list of a `PUT`; a secret without a new value goes without one, which keeps the stored value. */
export const extraOut = (rows: Extra[]): Row[] =>
  rows.map((e) => (e.value === undefined ? { name: e.name, secret: true } : { name: e.name, secret: e.secret, value: e.value }))

/** A setting's value of a `PUT`: null puts it back to the default. */
export const settingOut = (spec: Spec, v: string | boolean | null) => (v === null || v === '' ? null : spec.type === 'int' ? Number(v) : v)

/** The PUT body parts for what changed: only the touched settings (null resets), the whole extra list when edited. */
export function envBody(specs: Spec[], was: Draft, now: Draft, extraWas: Extra[], extraNow: Extra[], extraOn: boolean): Row {
  const body: Row = {}
  const changed: Row = {}
  for (const s of specs) {
    const a = was[s.key]
    const b = now[s.key]
    if (a === b) continue
    changed[s.key] = settingOut(s, b)
  }
  if (Object.keys(changed).length > 0) body.settings = changed
  if (extraOn && JSON.stringify(extraWas) !== JSON.stringify(extraNow)) {
    body.extra_env = extraOut(extraNow)
  }
  return body
}

/** Static addresses, host ports and extra networks, as the Network section edits them. */
export interface NetworkDraft { v4: string; v6: string; binds: Row[]; attach: string }

export const networkFrom = (g: Row): NetworkDraft => ({
  v4: typeof g.static_v4 === 'string' ? g.static_v4 : '',
  v6: typeof g.static_v6 === 'string' ? g.static_v6 : '',
  binds: Array.isArray(g.binds) ? (g.binds as Row[]) : [],
  attach: strings(g.attach).join(', '),
})

/** Keys the form does not edit (a per-container address mapping, host_ip_*) are carried through unchanged. */
export function networkOut(stored: Row, d: NetworkDraft): Row {
  const g: Row = { ...stored, binds: d.binds, attach: words(d.attach) }
  for (const [k, v] of [['static_v4', d.v4], ['static_v6', d.v6]] as const) {
    if (typeof stored[k] === 'object' && stored[k] !== null) continue
    g[k] = v.trim() === '' ? null : v.trim()
  }
  return g
}
