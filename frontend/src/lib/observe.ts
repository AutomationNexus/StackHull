import type { Schemas } from '../api/client'

export type Agent = Schemas['ObserveAgent']
export type AgentRow = Schemas['AgentRow']
export type Kind = Agent['kind']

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

/** The base-URL rule the server enforces: https, a host, an optional port, nothing else (a push token never travels over plain http). */
export function baseUrlError(value: string, what: string): string | undefined {
  const text = value.trim()
  if (!text) return `${what} needs a base URL.`
  let url: URL
  try {
    url = new URL(text)
  } catch {
    return 'Enter an https:// URL with a host.'
  }
  if (url.protocol === 'http:') return 'Use https://: a push token is never sent over plain http.'
  if (url.protocol !== 'https:') return 'Use https://.'
  if (url.username || url.password) return 'Remove the embedded username or password.'
  if (url.pathname !== '/' || url.search || url.hash || text.includes('?') || text.includes('#')) {
    return 'Use the host only, with no path, query or fragment.'
  }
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

export type Receipt = 'never' | 'no-token' | 'ok' | 'silent' | 'error'

/**
 * What the last push says about an agent. Blindness never reads as healthy: no push yet is `never` (or `no-token`
 * when nothing could have pushed) and a push older than the silence limit is `silent`. `error` is a push the hub
 * turned away after the last good one (an accepted push clears it), so it outranks the age.
 */
export function receipt(row: AgentRow, silentS: number, now = Date.now()): Receipt {
  if (row.last_error) return 'error'
  const last = row.last_push_at ? Date.parse(row.last_push_at) : Number.NaN
  if (Number.isNaN(last)) return row.live_count === 0 ? 'no-token' : 'never'
  return now - last > silentS * 1000 ? 'silent' : 'ok'
}

/** The silence limit the server reports, or its own default when settings have not loaded. */
export const DEFAULT_SILENT_S = 180
