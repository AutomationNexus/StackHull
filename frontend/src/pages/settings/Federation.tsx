import { useCallback, useEffect, useRef, useState } from 'react'
import { api, describeError, fieldMessage, post, type ApiError, type Schemas } from '../../api/client'
import { useAction } from '../../api/useAction'
import { useApi } from '../../api/useApi'
import { Alert } from '../../components/ui/Alert'
import { Badge } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { Field, Input, Select, Toggle } from '../../components/ui/Field'
import { PageHeader } from '../../components/ui/PageHeader'
import { Panel } from '../../components/ui/Panel'
import { CircleCheck } from '../../components/ui/icons'
import { when } from '../dashboard/format'
import { SITE_ID, siteNameError, targetError } from '../../lib/federation'

type Group = Schemas['FederationSettingsResponse']
type Role = Schemas['FederationSettings']['role']
type Patch = Schemas['FederationSettingsPatch']
type Site = Schemas['FederationSite']

/** One editable row; `key` only keeps React's identity stable while rows are added and removed. */
interface Draft {
  key: number
  id: string
  name: string
  target: string
  enabled: boolean
}

/** What this page knows about a row's stored token: it cannot read one back, so every row starts unknown. */
type TokenState = 'unknown' | 'stored' | 'none'
interface TokenRow {
  value: string
  state: TokenState
  error: string | null
  busy: boolean
}

const EMPTY_TOKEN: TokenRow = { value: '', state: 'unknown', error: null, busy: false }
const TOKEN_LABEL: Record<TokenState, string> = { unknown: 'unknown', stored: 'token stored', none: 'no token' }

const ROLE_HELP: Record<Role, string> = {
  off: 'Off: this site neither serves a federation view nor reads one.',
  hub: 'Hub: reads the sites below. It never writes to them and holds no copy of their data.',
  spoke: 'Spoke: serves this site’s metrics to a hub that holds this site’s token.',
}

const NO_SITES: Site[] = []

const sameSite = (a: Site, b: Draft) => {
  const target = (t: string) => t.trim().replace(/\/+$/, '')
  return a.id === b.id.trim().toLowerCase() && a.name === b.name.trim()
    && target(a.target) === target(b.target) && (a.enabled ?? true) === b.enabled
}

/** The server's per-row message from a 422 `detail.errors` entry that names `sites[index].field`. */
function siteFieldError(failure: unknown, index: number, field: string): string | undefined {
  const errors = (failure as ApiError | null)?.detail?.errors
  if (!Array.isArray(errors)) return undefined
  const hit = errors.find((x: unknown) => {
    const loc = (x as { loc?: unknown[] } | null)?.loc
    return Array.isArray(loc) && loc.map(String).includes('sites')
      && loc.map(String).includes(String(index)) && loc.map(String).includes(field)
  }) as { msg?: unknown } | undefined
  return typeof hit?.msg === 'string' ? hit.msg : undefined
}

/** A hub's fleet rows, fetched once and shared by the checklist and the form's token state. */
function useFleet(hub: boolean, sites: Site[]) {
  const [rows, setRows] = useState<Schemas['FleetRow'][] | null>(null)
  const [nonce, setNonce] = useState(0)
  const reload = useCallback(() => setNonce((n) => n + 1), [])

  useEffect(() => {
    if (!hub || sites.length === 0) return
    let cancelled = false
    void (async () => {
      try {
        const result = await api<Schemas['FleetRow'][]>('/api/federation/fleet')
        if (!cancelled) setRows(result)
      } catch {
        // A 409 means this site is not (or no longer) a hub; a failed read leaves the step to do.
        if (!cancelled) setRows(null)
      }
    })()
    return () => { cancelled = true }
  }, [hub, sites, nonce])

  return { rows, reload }
}

/**
 * Settings → Federation: this site’s role, a hub’s read-only site list, and the bearer the site
 * serves to a hub. Independent sites only; nothing here writes to another site.
 */
export function Federation() {
  const settings = useApi<Group>('/api/settings/federation')
  const site = useApi<Schemas['SiteSettingsResponse']>('/api/settings/site')
  const token = useApi<Schemas['FederationTokenStatus']>('/api/federation/token')
  const role = settings.data?.values.role
  const sites = settings.data?.values.sites ?? NO_SITES
  const fleet = useFleet(role === 'hub', sites)
  return (
    <div className="stack nu-page">
      <PageHeader title="Federation"
        summary="Show several independent StackHull sites in one read-only fleet view." />
      {settings.error && <p role="alert">{settings.error}</p>}
      {settings.data ? (
        <>
          <SetupChecklist settings={settings.data} site={site.data} siteError={site.error}
            tokenPresent={token.data?.present} fleetRows={fleet.rows} />
          <Form settings={settings.data} fleetRows={fleet.rows} onSaved={settings.reload}
            onTokenChanged={fleet.reload} />
          <TokenPanel role={settings.data.values.role} token={token} />
        </>
      ) : !settings.error && <Panel title="Federation" loading>{null}</Panel>}
    </div>
  )
}

const STATE_LABEL = { done: 'done', todo: 'to do', na: 'n/a' } as const
type ChecklistState = keyof typeof STATE_LABEL
interface ChecklistItem { label: string; state: ChecklistState; note?: string }

/** The short path from a fresh install to a working link, with each step's state read from what is saved. */
function SetupChecklist({ settings, site, siteError, tokenPresent, fleetRows }: {
  settings: Group
  site?: Schemas['SiteSettingsResponse']
  siteError?: string
  tokenPresent?: boolean
  fleetRows: Schemas['FleetRow'][] | null
}) {
  const role = settings.values.role
  const sites = settings.values.sites ?? NO_SITES
  const siteId = site?.values.id ?? null
  const enabled = sites.filter((s) => s.enabled ?? true)
  const rows = fleetRows ?? []
  const hubSitesReady = enabled.length > 0
    && enabled.every((s) => rows.find((r) => r.site === s.id)?.token_present === true)

  const items: ChecklistItem[] = [
    { label: 'Choose a role', state: role !== 'off' ? 'done' : 'todo' },
    role === 'spoke'
      ? { label: "Set this site’s id", state: siteId ? 'done' : 'todo' }
      : {
          label: "Set this site’s id", state: 'na',
          note: role === 'hub' ? 'not needed to read other sites' : 'not needed when standalone',
        },
    role === 'hub'
      ? { label: 'Mint this site’s token and store it on the hub', state: 'na', note: 'not needed on a hub' }
      : role === 'spoke'
        ? { label: 'Mint this site’s token and store it on the hub', state: tokenPresent ? 'done' : 'todo' }
        : { label: 'Mint this site’s token and store it on the hub', state: 'na', note: 'only a spoke needs one' },
    role === 'hub'
      ? { label: 'Add the site on the hub and paste its token', state: hubSitesReady ? 'done' : 'todo' }
      : role === 'spoke'
        ? { label: 'Add the site on the hub and paste its token', state: 'na', note: 'done on the hub' }
        : { label: 'Add the site on the hub and paste its token', state: 'na', note: 'only a hub lists sites' },
  ]

  return (
    <Panel title="Get started">
      <ol className="federation-checklist" aria-label="Federation setup checklist">
        {items.map((item) => (
          <li key={item.label} data-state={item.state}>
            <span className="federation-checklist-state">
              {item.state === 'done' && <CircleCheck />}
              <Badge tone={item.state === 'done' ? 'ok' : undefined}>{STATE_LABEL[item.state]}</Badge>
            </span>
            <span>
              {item.label}
              {item.note && <span className="muted">{` (${item.note})`}</span>}
            </span>
          </li>
        ))}
      </ol>
      {siteError && <p role="alert">{siteError}</p>}
    </Panel>
  )
}

function Form({ settings, fleetRows, onSaved, onTokenChanged }: {
  settings: Group
  fleetRows: Schemas['FleetRow'][] | null
  onSaved: () => void
  onTokenChanged: () => void
}) {
  const values = settings.values
  const [role, setRole] = useState<Role>(values.role)
  const [interval, setInterval] = useState(String(values.scrape_interval_s))
  const [drafts, setDrafts] = useState<Draft[]>(() =>
    (values.sites ?? []).map((s, i) => ({ key: i, id: s.id, name: s.name, target: s.target, enabled: s.enabled ?? true })))
  const nextKey = useRef((values.sites ?? []).length)
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [saved, setSaved] = useState(false)
  const [tokens, setTokens] = useState<Record<number, TokenRow>>({})
  const { error, failure, pending, run } = useAction()

  const roleLocked = settings.read_only.includes('role')
  const sitesLocked = settings.read_only.includes('sites')
  const intervalLocked = settings.read_only.includes('scrape_interval_s')

  // A token cannot be read back, so a saved site whose fleet row reports one offers Remove instead of
  // looking absent. Local edits win; the rows come from the page's single shared fleet fetch.
  const [initialSites] = useState(values.sites ?? [])
  const fleetBySite = new Map((fleetRows ?? []).map((row) => [row.site, row]))
  const derivedTokenRow = (key: number) => {
    const saved = initialSites[key]
    const row = saved ? fleetBySite.get(saved.id) : undefined
    return row ? { ...EMPTY_TOKEN, state: row.token_present ? 'stored' : 'none' } : EMPTY_TOKEN
  }
  const tokenRow = (key: number) => tokens[key] ?? derivedTokenRow(key)
  const patchToken = (key: number, patch: Partial<TokenRow>) =>
    setTokens((rows) => ({ ...rows, [key]: { ...(rows[key] ?? derivedTokenRow(key)), ...patch } }))

  // Only a site the server already lists can receive a token: the route names it by its saved id.
  const savedIds = new Set((values.sites ?? []).map((s) => s.id))
  const siteOf = (d: Draft) => d.id.trim().toLowerCase()

  const touch = () => { setSaved(false); setErrors({}) }
  const update = (key: number, patch: Partial<Draft>) => {
    touch()
    if (patch.id !== undefined) patchToken(key, EMPTY_TOKEN) // a new id is a different site and secret
    setDrafts((rows) => rows.map((r) => (r.key === key ? { ...r, ...patch } : r)))
  }
  const addSite = () => {
    if (sitesLocked) return
    touch()
    setDrafts((rows) => [...rows, { key: nextKey.current++, id: '', name: '', target: '', enabled: true }])
  }
  const removeSite = (key: number) => {
    touch()
    setDrafts((rows) => rows.filter((r) => r.key !== key))
  }

  // Only what changed; a role that stops being a hub clears its site list in the same patch, because the
  // server refuses a site list on a non-hub.
  const patch = (): Patch => {
    const out: Patch = {}
    if (role !== values.role) out.role = role
    if (role !== 'hub') {
      if ((values.sites ?? []).length) out.sites = []
      return out
    }
    const current = values.sites ?? []
    if (drafts.length !== current.length || drafts.some((d, i) => !sameSite(current[i], d))) {
      out.sites = drafts.map((d) => ({
        id: d.id.trim().toLowerCase(), name: d.name.trim(), target: d.target.trim(), enabled: d.enabled,
      }))
    }
    if (interval !== String(values.scrape_interval_s)) out.scrape_interval_s = Number(interval)
    return out
  }

  const validate = (): boolean => {
    if (role !== 'hub') return true
    const out: Record<string, string> = {}
    const version = Number(interval)
    if (!Number.isInteger(version) || version < 15 || version > 3600) {
      out.interval = 'Between 15 and 3600 seconds.'
    }
    const seen = new Set<string>()
    for (const d of drafts) {
      const id = d.id.trim()
      if (!SITE_ID.test(id)) out[`${d.key}.id`] = 'Use 1-32 lowercase letters, digits or interior hyphens.'
      else if (seen.has(id)) out[`${d.key}.id`] = 'Site ids must be unique.'
      if (SITE_ID.test(id)) seen.add(id)
      const nameError = siteNameError(d.name)
      if (nameError) out[`${d.key}.name`] = nameError
      const urls = targetError(d.target)
      if (urls) out[`${d.key}.target`] = urls
    }
    setErrors(out)
    return Object.keys(out).length === 0
  }

  const save = () =>
    run(async () => {
      if (!validate()) return
      const p = patch()
      if (Object.keys(p).length) await api('/api/settings/federation', { method: 'PUT', body: p })
      setSaved(true)
      onSaved()
    })

  // A token write is scoped to its row: its error shows under that row, never in the form's banner.
  const tokenPath = (d: Draft) => `/api/federation/sites/${encodeURIComponent(siteOf(d))}/token`
  const saveToken = async (d: Draft) => {
    const value = tokenRow(d.key).value
    patchToken(d.key, { error: null, busy: true })
    try {
      await api(tokenPath(d), { method: 'PUT', body: { token: value } })
      patchToken(d.key, { value: '', state: 'stored', error: null, busy: false })
      onTokenChanged()
    } catch (e) {
      patchToken(d.key, { error: describeError(e), busy: false })
    }
  }
  const removeToken = async (d: Draft) => {
    patchToken(d.key, { error: null, busy: true })
    try {
      await api(tokenPath(d), { method: 'DELETE' })
      patchToken(d.key, { value: '', state: 'none', error: null, busy: false })
      onTokenChanged()
    } catch (e) {
      patchToken(d.key, { error: describeError(e), busy: false })
    }
  }

  return (
    <form className="stack" onSubmit={(e) => { e.preventDefault(); void save() }}>
      <Panel title="Federation role">
        <Field label="Role" id="federation-role"
          help={roleLocked ? settings.read_only_reasons.role : ROLE_HELP[role]}
          error={fieldMessage(failure, 'role')}>
          <Select id="federation-role" value={role} disabled={roleLocked}
            options={[
              { value: 'off', label: 'Off' },
              { value: 'hub', label: 'Hub' },
              { value: 'spoke', label: 'Spoke' },
            ]}
            onChange={(e) => { touch(); setRole(e.target.value as Role) }} />
        </Field>
        {role === 'hub' && (
          <Field label="Scrape interval (seconds)" id="federation-interval"
            help={intervalLocked ? settings.read_only_reasons.scrape_interval_s
              : 'How often the hub reads each site. A failed read keeps the last good counters for three intervals.'}
            error={errors.interval ?? fieldMessage(failure, 'scrape_interval_s')}>
            <Input id="federation-interval" type="number" min={15} max={3600} value={interval}
              disabled={intervalLocked} inputMode="numeric"
              onChange={(e) => { touch(); setInterval(e.target.value) }} />
          </Field>
        )}
      </Panel>

      {role === 'hub' && (
        <Panel title="Sites">
          <div className="fleet-sites" role="group" aria-label="Federation sites">
            {drafts.map((d, i) => {
              const token = tokenRow(d.key)
              const label = d.name.trim() || `site ${i + 1}`
              const savedSite = savedIds.has(siteOf(d))
              return (
                <fieldset key={d.key} className="fleet-site-row" data-disabled={!d.enabled || undefined}>
                  <legend>{d.name.trim() ? `Site ${i + 1}: ${d.name.trim()}` : `Site ${i + 1}`}</legend>
                  <div className="fleet-site-grid">
                    <Field label="Site id" id={`fed-site-${d.key}-id`}
                      help="1-32 lowercase letters, digits or interior hyphens; the id the spoke reports."
                      error={errors[`${d.key}.id`] ?? siteFieldError(failure, i, 'id')}>
                      <Input id={`fed-site-${d.key}-id`} value={d.id} placeholder="node-b" disabled={sitesLocked}
                        onChange={(e) => update(d.key, { id: e.target.value.toLowerCase() })} />
                    </Field>
                    <Field label="Name" id={`fed-site-${d.key}-name`} help="What people read in the fleet view."
                      error={errors[`${d.key}.name`] ?? siteFieldError(failure, i, 'name')}>
                      <Input id={`fed-site-${d.key}-name`} value={d.name} placeholder="Node B" disabled={sitesLocked}
                        onChange={(e) => update(d.key, { name: e.target.value })} />
                    </Field>
                    <Field label="Target" id={`fed-site-${d.key}-target`}
                      help={d.enabled ? 'https://host[:port], no path.' : 'The target of a disabled site is read-only.'}
                      error={errors[`${d.key}.target`] ?? siteFieldError(failure, i, 'target')}>
                      <Input id={`fed-site-${d.key}-target`} value={d.target} placeholder="https://node-b.example.com"
                        disabled={sitesLocked || !d.enabled} inputMode="url"
                        onChange={(e) => update(d.key, { target: e.target.value })} />
                    </Field>
                  </div>
                  <div className="fleet-site-token">
                    <Field label={`Token for ${label}`} id={`fed-site-${d.key}-token`}
                      help={savedSite
                        ? 'Mint it on the spoke, then paste it here. This hub stores it and never shows it again.'
                        : 'Save this site first; its token is stored under the saved site id.'}
                      error={token.error ?? undefined}>
                      <Input id={`fed-site-${d.key}-token`} type="password" autoComplete="off" value={token.value}
                        placeholder="spoke token" disabled={sitesLocked || !savedSite}
                        onChange={(e) => patchToken(d.key, { value: e.target.value, error: null })} />
                    </Field>
                    <div className="fleet-token-actions">
                      <Button size="sm" busy={token.busy} disabled={sitesLocked || !savedSite || !token.value}
                        aria-label={`Save token for ${label}`} onClick={() => void saveToken(d)}>Save token</Button>
                      {token.state === 'stored' && (
                        <Button size="sm" variant="danger" busy={token.busy} disabled={sitesLocked}
                          aria-label={`Remove token for ${label}`} onClick={() => void removeToken(d)}>Remove</Button>
                      )}
                      <span className="muted" role="status">{TOKEN_LABEL[token.state]}</span>
                    </div>
                  </div>
                  <div className="fleet-site-foot">
                    <Toggle label="Enabled" id={`fed-site-${d.key}-enabled`} checked={d.enabled}
                      aria-label={`Enable ${label}`}
                      disabled={sitesLocked} onChange={(e) => update(d.key, { enabled: e.target.checked })} />
                    <Button variant="danger" size="sm" disabled={sitesLocked}
                      aria-label={`Remove ${label}`}
                      onClick={() => removeSite(d.key)}>Remove</Button>
                  </div>
                </fieldset>
              )
            })}
          </div>
          <div className="actions row">
            <Button disabled={sitesLocked} onClick={addSite}>Add site</Button>
          </div>
          <p className="muted">
            A disabled site stays listed but is not read; its target is kept for when it is enabled again.
          </p>
        </Panel>
      )}

      {role !== 'hub' && (values.sites ?? []).length > 0 && (
        <Alert tone="info">Saving this role clears the hub’s site list, because only a hub lists sites.</Alert>
      )}

      <div className="save-bar">
        {error && <p role="alert">{error}</p>}
        {saved && <p role="status">Saved.</p>}
        <Button type="submit" variant="primary" busy={pending}>Save</Button>
      </div>
    </form>
  )
}

interface TokenStatus {
  data?: Schemas['FederationTokenStatus']
  error?: string
  reload: () => void
}

/** This site’s bearer, shown once on mint; a read only ever says whether one is present. */
function TokenPanel({ role, token }: { role: Role; token: TokenStatus }) {
  const [minted, setMinted] = useState<string | null>(null)
  const [copied, setCopied] = useState(false)
  const { error, pending, run } = useAction()
  const canMint = role !== 'off'

  const generate = () =>
    run(async () => {
      const answer = await post<Record<string, string>>('/api/federation/token')
      setMinted(answer.token)
      setCopied(false)
      token.reload()
    })

  const copy = async () => {
    if (!minted) return
    if (!navigator.clipboard) { setCopied(false); return }
    try {
      await navigator.clipboard.writeText(minted)
      setCopied(true)
    } catch {
      setCopied(false) // the field is selectable; copying is a convenience, not the only way
    }
  }

  return (
    <Panel title="This site’s token">
      {token.error && <p role="alert">{token.error}</p>}
      {error && <p role="alert">{error}</p>}
      <p>{token.data?.present
        ? `A token is present${token.data.rotated_hint ? `; last written ${when(token.data.rotated_hint)}` : ''}.`
        : 'No token yet.'}</p>
      <p className="muted">
        {role === 'hub'
          ? 'Each site’s token is kept on this hub in its secret store as federation-<site-id>; the hub only ever reads that site’s metrics.'
          : 'On a spoke, generate a token here and store it on the hub as federation-<site-id>. The hub never writes to a spoke; it only reads this site’s metrics.'}
      </p>
      <div className="fleet-token-actions">
        <Button variant="primary" busy={pending} disabled={!canMint} onClick={() => void generate()}>
          Generate token
        </Button>
        {!canMint && <span className="muted">Set the role to spoke and save it before minting a token.</span>}
      </div>
      {minted && (
        <div>
          <input className="fleet-token-value" readOnly value={minted} aria-label="New federation token"
            onFocus={(e) => e.currentTarget.select()} />
          <div className="fleet-token-actions">
            <Button onClick={() => void copy()}>Copy</Button>
            {copied && <span role="status">Copied.</span>}
          </div>
          <Alert tone="warn">This token is shown once. Copy it now; a later visit only reports that one is present.</Alert>
        </div>
      )}
    </Panel>
  )
}
