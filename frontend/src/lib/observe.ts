import type { Schemas } from '../api/client'

export type Agent = Schemas['ObserveAgent']
export type AgentRow = Schemas['AgentRow']
export type Kind = Agent['kind']

/** The agent's own route. */
export const agentPath = (id: string) => `/api/observe/agents/${encodeURIComponent(id)}`

export const KIND_LABEL: Record<Kind, string> = { node: 'Node', site: 'Site' }

/** The id and site rule the server enforces: 1-32 lowercase letters, digits or interior hyphens. */
export const SLUG = /^[a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?$/
export const SLUG_ERROR = 'Use 1-32 lowercase letters, digits or interior hyphens.'

/** The same display-name rule the server enforces: 1-64 characters, no control characters. */
export function nameError(value: string): string | undefined {
  const text = value.trim()
  if (!text) return 'An agent needs a name.'
  if (text.length > 64) return 'At most 64 characters.'
  if ([...text].some((ch) => ch.charCodeAt(0) < 32 || ch.charCodeAt(0) === 127)) {
    return 'Must not contain control characters.'
  }
  return undefined
}

/** A DNS name, as the server's `_url_host_ok` reads one (a bracketed IPv6 address is checked apart). */
const URL_HOST = /^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?)*\.?$/i

const URL_V6 = /^\[[0-9a-f:.]+\]$/i
const URL_HOST_MAX = 253

/**
 * The base-URL rule the server enforces for a hub URL and an agent's ingest URL (`core.settings._base_url` with
 * `https_only`): no control characters, a literal `https://`, a host, an optional port, nothing else (a push token
 * never travels over plain http, so `http://` is refused here as it is there). The text is checked before the browser's URL parser sees it: that parser repairs
 * `https:\\host`, `https:/host` and `https://a b` into URLs the server refuses, or reads differently, so an address
 * it accepts here could still send the token somewhere else.
 */
export function baseUrlError(value: string, what: string): string | undefined {
  const text = value.trim()
  if (!text) return `${what} needs a base URL.`
  // The server refuses every control character first (the browser's URL parser silently drops tab, CR and LF).
  if ([...text].some((ch) => ch.charCodeAt(0) < 32 || ch.charCodeAt(0) === 127)) {
    return 'Must not contain control characters: enter an https:// URL with a host.'
  }
  if (/[\s\\]/.test(text)) return 'Remove the spaces and backslashes: enter an https:// URL with a host.'
  // The server reads a host as ASCII letters, digits and hyphens only; the browser would turn an accented one into
  // its xn-- form and accept it, so write that form here.
  if (/[^\x20-\x7f]/.test(text)) return 'Use ASCII only: write an international host name in its xn-- form.'
  if (/^http:\/\//i.test(text)) return 'Use https://: a push token is never sent over plain http.'
  if (!/^https:\/\//i.test(text)) return 'Start with https:// (for example https://hub.example.com).'
  const authority = text.slice('https://'.length).split(/[/?#]/, 1)[0]
  if (!authority) return 'Enter an https:// URL with a host.'
  if (authority.includes('@')) return 'Remove the embedded username or password.'
  if (authority.includes('%')) return 'Enter an https:// URL with a valid host name or IP address.'
  let url: URL
  try {
    url = new URL(text)
  } catch {
    return 'Enter an https:// URL with a host.'
  }
  if (url.protocol !== 'https:' || !url.hostname) return 'Enter an https:// URL with a host.'
  // The server also caps a host name at 253 characters.
  if (!URL_V6.test(url.hostname) && (url.hostname.length > URL_HOST_MAX || !URL_HOST.test(url.hostname))) {
    return 'Enter an https:// URL with a valid host name or IP address.'
  }
  // What follows the authority is read as typed: the URL parser folds `/.`, `/./`, `/..` and `/%2e` into `/`, but the
  // server keeps the path as written and refuses it. Only nothing, or one slash, may follow the host.
  const rest = text.slice('https://'.length + authority.length)
  if (rest !== '' && rest !== '/') return 'Use the host only, with no path, query or fragment.'
  return undefined
}

/** One form's worth of an agent: text stays text until it is sent. */
export interface Draft {
  id: string
  name: string
  kind: Kind
  site: string
  ingestUrl: string
  expected: boolean
}

export const EMPTY_DRAFT: Draft = { id: '', name: '', kind: 'node', site: '', ingestUrl: '', expected: true }

export const draftOf = (a: Agent): Draft => ({
  id: a.id, name: a.name, kind: a.kind, site: a.site, ingestUrl: a.ingest_url ?? '', expected: a.expected ?? true,
})

/** Field problems of a draft, keyed by field; empty when it can be sent. `taken` are the ids already registered. */
export function draftErrors(d: Draft, taken: ReadonlySet<string>): Record<string, string> {
  const out: Record<string, string> = {}
  const id = d.id.trim()
  if (!SLUG.test(id)) out.id = SLUG_ERROR
  else if (taken.has(id)) out.id = 'An agent with this id already exists.'
  const name = nameError(d.name)
  if (name) out.name = name
  // The site label defaults to the id, so an empty one is only a problem when the id cannot stand in for it.
  const site = d.site.trim() || id
  if (!SLUG.test(site)) out.site = SLUG_ERROR
  if (d.ingestUrl.trim()) {
    const bad = baseUrlError(d.ingestUrl, 'The ingest URL')
    if (bad) out.ingestUrl = bad
  }
  return out
}

/** The body for adding an agent. */
export const agentOf = (d: Draft): Agent => ({
  id: d.id.trim(),
  name: d.name.trim(),
  kind: d.kind,
  site: d.site.trim() || d.id.trim(),
  expected: d.expected,
  ...(d.ingestUrl.trim() ? { ingest_url: d.ingestUrl.trim() } : {}),
})

/** The patch for editing one: the fields the form owns, so the agent's scrapes and probes are left as they are. */
export const patchOf = (d: Draft) => ({
  name: d.name.trim(),
  kind: d.kind,
  site: d.site.trim() || d.id.trim(),
  expected: d.expected,
  ingest_url: d.ingestUrl.trim() || null,
})

/** What the server says an agent's push state is: its own receipt times decide, never this browser or the agent. */
export type Status = AgentRow['status']
/** `unknown` is only ever made here: the list could not be refreshed, so nobody can vouch for the status on screen. */
export type Shown = Status | 'unknown'
type ChipTone = 'ok' | 'warn' | 'fail' | undefined

export const DASH = '—'

/**
 * One chip per server status. The server settles the order (disabled, then no live token, then never pushed, then
 * the age of the last accepted push), so a disabled or token-less agent never reads as pushing whatever its last
 * push, and this page only names the state. A `disabled` agent is neutral: it is shown, never alerted on.
 */
export const STATUS_CHIP: Record<Shown, { tone: ChipTone; text: string }> = {
  ok: { tone: 'ok', text: 'pushing' },
  stale: { tone: 'fail', text: 'silent' },
  waiting: { tone: 'warn', text: 'never pushed' },
  'no-token': { tone: 'warn', text: 'no live token' },
  pending: { tone: undefined, text: 'waiting for first push' },
  disabled: { tone: undefined, text: 'disabled' },
  unknown: { tone: 'warn', text: 'status unknown' },
}

/**
 * The status to show: the server's, or `unknown` when the list behind it could not be refreshed. An agent that was
 * switched off is the exception: that is a setting, not a measurement, so a list that cannot vouch for the pushes
 * still says it is disabled, and keeps its neutral look instead of turning into a warning.
 */
export const shownStatus = (row: AgentRow, known: boolean): Shown => {
  if (known) return row.status
  if (row.status === 'pending' || awaitsFirstPush(row.agent)) return 'pending'
  return row.status === 'disabled' || row.agent.expected === false ? 'disabled' : 'unknown'
}

/**
 * An agent the upgrade from 1.x left quiet until its first accepted push turns its alerting on (`auto_expect`). Like
 * a disabled one it is never alerted on yet, but it is not the operator's choice of quiet, so it is named apart.
 */
export const awaitsFirstPush = (agent: AgentRow['agent']): boolean => agent.expected === false && agent.auto_expect === true

/**
 * The body of a row's Disable/Enable button. It always clears `auto_expect`: the operator's choice sticks, and an
 * agent waiting for its first push that is disabled stays quiet after that push too.
 */
export const toggleOf = (agent: AgentRow['agent']) => ({
  expected: awaitsFirstPush(agent) ? false : !(agent.expected ?? true),
  auto_expect: false,
})

/** A health chip: `sr` is what a screen reader hears in place of a text that is only a dash. */
export type HealthChip = { tone: ChipTone; text: string; sr?: string }

/**
 * The health chip of one row, from the server's `healthy` and `facts`. Never green without `healthy`, and never a
 * guess: a site that pushes but whose facts the hub could not read says so, instead of reading healthy or unhealthy.
 * An agent that is not pushing has no health to report: its status chip already says why, so health is a dash.
 */
export function healthChip(row: AgentRow, known: boolean): HealthChip {
  const status = shownStatus(row, known)
  if (status === 'unknown') return { tone: 'warn', text: 'health unknown' }
  if (status !== 'ok') return { tone: undefined, text: DASH, sr: 'no health to report while it is not pushing' }
  if (row.healthy) return { tone: 'ok', text: 'healthy' }
  const unhealthy = row.facts?.apps_unhealthy
  if (unhealthy != null && unhealthy > 0) return { tone: 'fail', text: `${unhealthy} unhealthy` }
  return { tone: 'warn', text: 'health unknown' }
}


/** One fact for a table cell: the number or text, or a dash when the hub has none (a node agent, a silent site, no Prometheus). */
export const factText = (value: string | number | null | undefined): string => (value == null || value === '' ? DASH : String(value))

/** The silence limit the server reports, or its own default when settings have not loaded. */
export const DEFAULT_SILENT_S = 180

/** How often the Fleet list is read again: a site that has stopped pushing turns up there within about this long. */
export const FLEET_POLL_MS = 30_000
