import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router'
import { api, fieldMessage, post, type Schemas } from '../../api/client'
import { useAction } from '../../api/useAction'
import { useApi } from '../../api/useApi'
import { Alert } from '../../components/ui/Alert'
import { Badge } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { EmptyState } from '../../components/ui/EmptyState'
import { Field, Input, Select, Toggle } from '../../components/ui/Field'
import { PageHeader } from '../../components/ui/PageHeader'
import { Panel } from '../../components/ui/Panel'
import {
  DEFAULT_PORT, EMPTY_DRAFT, KIND_LABEL, credentialError, draftErrors, draftOf, needsCredential, targetOf,
  type Draft, type Kind, type Target,
} from '../../lib/observe'

type Group = Schemas['ObserveSettingsResponse']
type Row = Schemas['ObserveTargetRow']

const NO_TARGETS: Target[] = []
const NO_ROWS: Row[] = []
const KIND_HELP: Record<Kind, string> = {
  node: 'A host running node_exporter, read directly for CPU, memory, disks and network.',
  pve: 'A Proxmox VE host, read through its API with an API token.',
}
const ADDRESS_PLACEHOLDER: Record<Kind, string> = { node: 'nas.example.com', pve: '10.0.0.2' }

const putTargets = (targets: Target[]) => api('/api/settings/observe', { method: 'PUT', body: { targets } })

/** The small facts a row shows after its address: what is set beyond the defaults. */
function details(t: Target): string {
  const parts = [
    t.name ? `id ${t.id}` : null,
    t.host ? `host ${t.host}` : null,
    t.role ? `role ${t.role}` : null,
    t.site ? `site ${t.site}` : null,
    t.interval_s ? `every ${t.interval_s} s` : null,
    t.alerts ? null : 'alerts off',
  ].filter(Boolean)
  return parts.length ? parts.join(' · ') : 'No extra labels'
}

/**
 * Settings → Observe: the hosts outside StackHull that the Observe stack's Prometheus scrapes. The list is the
 * `observe` settings group; each target's credential is kept in the secret store and only ever reported as
 * stored or missing.
 */
export function Observe() {
  const settings = useApi<Group>('/api/settings/observe')
  const rows = useApi<Row[]>('/api/observe/targets')
  const [editing, setEditing] = useState<string | null>(null)
  const [formKey, setFormKey] = useState(0)
  const [flash, setFlash] = useState<string | null>(null)

  const targets = settings.data?.values.targets ?? NO_TARGETS
  const locked = settings.data?.read_only.includes('targets') ?? false
  const labelOf = (id: string) => targets.find((t) => t.id === id)?.name ?? id

  const refresh = () => { settings.reload(); rows.reload() }
  const openForm = (id: string | null) => { setEditing(id); setFormKey((k) => k + 1); setFlash(null) }

  const saved = (message: string) => {
    refresh()
    setEditing(null)
    setFormKey((k) => k + 1)
    setFlash(message)
  }
  const remove = async (id: string) => {
    const label = labelOf(id)
    await putTargets(targets.filter((t) => t.id !== id))
    if (editing === id) openForm(null)
    refresh()
    setFlash(`Removed ${label}.`)
  }

  const editingTarget = editing ? targets.find((t) => t.id === editing) : undefined

  return (
    <div className="stack nu-page observe-page">
      <PageHeader title="Observe"
        summary="Add hosts outside StackHull for the Observe stack to watch. Its Prometheus reads their metrics and the alert rules cover them." />
      {settings.error && <p role="alert">{settings.error}</p>}
      {settings.data ? (
        <>
          {locked && <Alert tone="info">{settings.data.read_only_reasons.targets ?? 'The target list is read-only.'}</Alert>}
          <Panel title="Targets">
            {rows.error && <p role="alert">{rows.error}</p>}
            {flash && <p role="status">{flash}</p>}
            {targets.length === 0 ? (
              <EmptyState title="No targets yet">
                Add a host below. Nothing outside StackHull is scraped until you do.
              </EmptyState>
            ) : (
              <ul className="nu-list" aria-label="Observe targets">
                {targets.map((t) => (
                  <TargetRow key={t.id} target={t} row={(rows.data ?? NO_ROWS).find((r) => r.id === t.id)}
                    locked={locked} onEdit={() => openForm(t.id)} onRemove={() => remove(t.id)}
                    onCredentialChanged={rows.reload} />
                ))}
              </ul>
            )}
            <p className="observe-note">
              Check tests the saved target from this host: it builds the scrape configuration, then reads the host once.
            </p>
          </Panel>
          <TargetForm key={formKey} targets={targets} initial={editingTarget} locked={locked}
            onSaved={saved} onCancel={() => openForm(null)} />
          <ScrapePanel settings={settings.data} onSaved={settings.reload} />
        </>
      ) : !settings.error && <Panel title="Targets" loading>{null}</Panel>}
    </div>
  )
}

interface CheckResult { ok: boolean; text: string }

/** One configured target: what it is, whether its credential is stored, and its Check, Edit, Remove and credential. */
function TargetRow({ target: t, row, locked, onEdit, onRemove, onCredentialChanged }: {
  target: Target
  row?: Row
  locked: boolean
  onEdit: () => void
  onRemove: () => Promise<void>
  onCredentialChanged: () => void
}) {
  const label = t.name ?? t.id
  const needs = row?.needs_secret ?? needsCredential(t)
  const stored = row?.secret_present
  // The server's flag when the list loaded, else the same rule on the saved target: basic or bearer over plain http
  const clearCredential = row?.credential_over_http ?? (t.kind === 'node' && t.scheme === 'http' && t.auth !== 'none')
  const [confirming, setConfirming] = useState(false)
  const [result, setResult] = useState<CheckResult | null>(null)
  const [value, setValue] = useState('')
  const [valueError, setValueError] = useState<string | null>(null)
  const [note, setNote] = useState<string | null>(null)
  const check = useAction()
  const removal = useAction()
  const credential = useAction()

  const secretPath = `/api/observe/targets/${encodeURIComponent(t.id)}/secret`

  const runCheck = () => {
    setResult(null)
    return check.run(async () => {
      const r = await post<Schemas['ObserveTestResult']>(`/api/observe/targets/${encodeURIComponent(t.id)}/test`)
      const status = r.status != null && !r.detail.includes('HTTP') ? ` (HTTP ${r.status})` : ''
      setResult({ ok: r.ok, text: `${r.detail}${status}` })
    })
  }

  const saveCredential = () => {
    const refused = credentialError(value)
    setNote(null)
    setValueError(refused ?? null)
    if (refused) return Promise.resolve()
    return credential.run(async () => {
      await api(secretPath, { method: 'PUT', body: { value: value.trim() } })
      setValue('') // the value is never read back, so it never stays on screen either
      setNote('Credential saved.')
      onCredentialChanged()
    })
  }
  const removeCredential = () => {
    setNote(null)
    setValueError(null)
    return credential.run(async () => {
      await api(secretPath, { method: 'DELETE' })
      setValue('')
      setNote('Credential removed.')
      onCredentialChanged()
    })
  }

  const credentialHelp = t.kind === 'pve'
    ? `The API token value for ${t.pve_user}!${t.pve_key_name}.`
    : t.auth === 'basic' ? `The password for ${t.auth_user}.` : 'The bearer value the host expects.'

  return (
    <li className="nu-row" data-enabled={t.enabled}>
      <div className="nu-head">
        <strong className="nu-name">{label}</strong>
        <Badge>{KIND_LABEL[t.kind]}</Badge>
        <Badge tone={t.enabled ? 'ok' : undefined}>{t.enabled ? 'enabled' : 'disabled'}</Badge>
        {!needs ? <Badge>no credential needed</Badge>
          : stored === undefined ? <Badge>credential unknown</Badge>
            : <Badge tone={stored ? 'ok' : 'warn'} dot>{stored ? 'credential stored' : 'credential missing'}</Badge>}
      </div>
      <p className="nu-meta"><span className="observe-address">{t.address}</span></p>
      <p className="nu-meta muted">{details(t)}</p>
      {clearCredential && (
        <Alert tone="warn">
          The credential is sent over plain HTTP and can be read on the network. Use https if the host offers it.
        </Alert>
      )}
      <div className="actions row">
        <Button size="sm" aria-label={`Edit ${label}`} disabled={locked} onClick={onEdit}>Edit</Button>
        <Button size="sm" aria-label={`Check ${label}`} busy={check.pending} onClick={() => void runCheck()}>Check</Button>
        <Button size="sm" variant="danger" aria-label={`Remove ${label}`} disabled={locked}
          onClick={() => setConfirming(true)}>Remove</Button>
      </div>
      {check.error && <p className="nu-meta" role="alert">{check.error}</p>}
      {result && (
        <p className="nu-meta observe-result" role="status">
          <Badge tone={result.ok ? 'ok' : 'fail'} dot>{result.ok ? 'Check passed' : 'Check failed'}</Badge>
          <span>{result.text}</span>
        </p>
      )}
      {needs && (
        <div className="observe-credential">
          <Field label={`Credential for ${label}`} id={`observe-${t.id}-credential`}
            help={`${credentialHelp} StackHull stores it and never shows it again.`}
            error={valueError ?? credential.error ?? undefined}>
            <Input type="password" autoComplete="off" value={value}
              placeholder={stored ? 'Enter a new value to replace it' : 'Paste the value'}
              onChange={(e) => { setValue(e.target.value); setValueError(null); setNote(null) }} />
          </Field>
          <div className="actions row">
            <Button size="sm" busy={credential.pending} disabled={!value}
              aria-label={`Save credential for ${label}`} onClick={() => void saveCredential()}>Save credential</Button>
            {stored && (
              <Button size="sm" variant="danger" busy={credential.pending}
                aria-label={`Remove credential for ${label}`} onClick={() => void removeCredential()}>
                Remove credential
              </Button>
            )}
            {note && <span className="muted" role="status">{note}</span>}
          </div>
        </div>
      )}
      {confirming && (
        <div className="nu-confirm" role="alertdialog" aria-label={`Remove ${label}?`}>
          <p>{`Remove ${label} and its stored credential?`}</p>
          {removal.error && <p role="alert">{removal.error}</p>}
          <div className="actions row">
            <Button size="sm" variant="danger" busy={removal.pending}
              onClick={() => void removal.run(onRemove)}>Confirm remove</Button>
            <Button size="sm" variant="ghost" onClick={() => setConfirming(false)}>Keep</Button>
          </div>
        </div>
      )}
    </li>
  )
}

/** The add form, or the edit form of one saved target. A saved target keeps its id: the id names its scrape job. */
function TargetForm({ targets, initial, locked, onSaved, onCancel }: {
  targets: Target[]
  initial?: Target
  locked: boolean
  onSaved: (message: string) => void
  onCancel: () => void
}) {
  const [draft, setDraft] = useState<Draft>(() => (initial ? draftOf(initial) : EMPTY_DRAFT))
  const [errors, setErrors] = useState<Record<string, string>>({})
  const { error, failure, pending, run } = useAction()
  const first = useRef<HTMLInputElement>(null)

  // Editing is the operator's own move from a row, so the form takes focus; a fresh page keeps it.
  useEffect(() => { if (initial) first.current?.focus() }, [initial])

  const set = (patch: Partial<Draft>) => { setDraft((d) => ({ ...d, ...patch })); setErrors({}) }
  const message = (key: string, field: string) => errors[key] ?? fieldMessage(failure, field)
  const label = initial ? (initial.name ?? initial.id) : ''

  const submit = () =>
    run(async () => {
      const taken = new Set(targets.filter((t) => t.id !== initial?.id).map((t) => t.id))
      const found = draftErrors(draft, taken)
      setErrors(found)
      if (Object.keys(found).length) return
      const next = targetOf(draft)
      await putTargets(initial ? targets.map((t) => (t.id === initial.id ? next : t)) : [...targets, next])
      onSaved(`${initial ? 'Saved' : 'Added'} ${next.name ?? next.id}.`)
    })

  const pve = draft.kind === 'pve'
  const needsSecret = pve || draft.auth !== 'none'

  return (
    <Panel title={initial ? `Edit ${label}` : 'Add a target'}>
      <form className="nu-form" noValidate onSubmit={(e) => { e.preventDefault(); void submit() }}>
        <div className="observe-grid">
          <Field label="Target id" id="observe-id"
            help={initial ? 'The id names the scrape job and the stored credential, so it cannot change.'
              : '1-32 lowercase letters, digits or interior hyphens. It names the scrape job and the stored credential.'}
            error={message('id', 'id')}>
            <Input value={draft.id} placeholder="nas" disabled={locked || Boolean(initial)}
              onChange={(e) => set({ id: e.target.value.toLowerCase() })} />
          </Field>
          <Field label="Kind" id="observe-kind" help={KIND_HELP[draft.kind]} error={message('kind', 'kind')}>
            <Select value={draft.kind} disabled={locked}
              options={[{ value: 'node', label: KIND_LABEL.node }, { value: 'pve', label: KIND_LABEL.pve }]}
              onChange={(e) => set({ kind: e.target.value as Kind })} />
          </Field>
          <Field label="Address" id="observe-address"
            help={`Host name or address, with a port if it is not ${DEFAULT_PORT[draft.kind]}. No http:// or path.`}
            error={message('address', 'address')}>
            <Input ref={first} value={draft.address} placeholder={ADDRESS_PLACEHOLDER[draft.kind]} disabled={locked}
              onChange={(e) => set({ address: e.target.value })} />
          </Field>
          <Field label="Name" id="observe-name" help="Optional. What people read instead of the id."
            error={message('name', 'name')}>
            <Input value={draft.name} placeholder="Storage box" disabled={locked}
              onChange={(e) => set({ name: e.target.value })} />
          </Field>
          <Field label="Scrape interval for this target (seconds)" id="observe-target-interval"
            help="Optional, 15-3600. Empty uses the default interval below." error={message('interval', 'interval_s')}>
            <Input type="number" min={15} max={3600} inputMode="numeric" value={draft.interval} disabled={locked}
              onChange={(e) => set({ interval: e.target.value })} />
          </Field>
        </div>

        {pve ? (
          <fieldset className="observe-fieldset">
            <legend>Proxmox VE API token</legend>
            <div className="observe-grid">
              <Field label="Proxmox user" id="observe-pve-user" help="user@realm that owns the token."
                error={message('pveUser', 'pve_user')}>
                <Input value={draft.pveUser} placeholder="monitor@pve" disabled={locked}
                  onChange={(e) => set({ pveUser: e.target.value })} />
              </Field>
              <Field label="Token id" id="observe-pve-key" help="The Token ID shown in Proxmox. Its value is the credential."
                error={message('pveKeyName', 'pve_key_name')}>
                <Input value={draft.pveKeyName} placeholder="stackhull" disabled={locked}
                  onChange={(e) => set({ pveKeyName: e.target.value })} />
              </Field>
            </div>
            <div className="observe-toggles">
              <Toggle label="Verify the TLS certificate" id="observe-verify-ssl" checked={draft.verifySsl} disabled={locked}
                onChange={(e) => set({ verifySsl: e.target.checked })} />
            </div>
          </fieldset>
        ) : (
          <fieldset className="observe-fieldset">
            <legend>Node exporter</legend>
            <div className="observe-grid">
              <Field label="Scheme" id="observe-scheme" error={message('scheme', 'scheme')}>
                <Select value={draft.scheme} disabled={locked}
                  options={[{ value: 'http', label: 'http' }, { value: 'https', label: 'https' }]}
                  onChange={(e) => set({ scheme: e.target.value as Draft['scheme'] })} />
              </Field>
              <Field label="Metrics path" id="observe-path"
                help="Usually /metrics. A reverse proxy may need a longer path."
                error={message('metricsPath', 'metrics_path')}>
                <Input value={draft.metricsPath} placeholder="/metrics" disabled={locked}
                  onChange={(e) => set({ metricsPath: e.target.value })} />
              </Field>
              <Field label="Authentication" id="observe-auth" error={message('auth', 'auth')}>
                <Select value={draft.auth} disabled={locked}
                  options={[
                    { value: 'none', label: 'None' },
                    { value: 'basic', label: 'Basic (user and password)' },
                    { value: 'bearer', label: 'Bearer value' },
                  ]}
                  onChange={(e) => set({ auth: e.target.value as Draft['auth'] })} />
              </Field>
              {draft.auth === 'basic' && (
                <Field label="User name" id="observe-auth-user" help="The password is stored as the credential."
                  error={message('authUser', 'auth_user')}>
                  <Input value={draft.authUser} placeholder="prometheus" disabled={locked}
                    onChange={(e) => set({ authUser: e.target.value })} />
                </Field>
              )}
            </div>
            {draft.scheme === 'https' && (
              <div className="observe-toggles">
                <Toggle label="Verify the TLS certificate" id="observe-tls-verify" checked={draft.tlsVerify}
                  disabled={locked} onChange={(e) => set({ tlsVerify: e.target.checked })} />
              </div>
            )}
          </fieldset>
        )}

        <fieldset className="observe-fieldset">
          <legend>Labels</legend>
          <div className="observe-grid">
            <Field label="Host label" id="observe-host" help="Empty uses the target id." error={message('host', 'host')}>
              <Input value={draft.host} placeholder="nas" disabled={locked} onChange={(e) => set({ host: e.target.value })} />
            </Field>
            <Field label="Role label" id="observe-role" help="Optional, such as hypervisor." error={message('role', 'role')}>
              <Input value={draft.role} placeholder="hypervisor" disabled={locked}
                onChange={(e) => set({ role: e.target.value })} />
            </Field>
            <Field label="Site label" id="observe-site" help="Optional." error={message('site', 'site')}>
              <Input value={draft.site} placeholder="home" disabled={locked} onChange={(e) => set({ site: e.target.value })} />
            </Field>
          </div>
        </fieldset>

        <div className="observe-toggles">
          <Toggle label="Enabled" id="observe-enabled" checked={draft.enabled} disabled={locked}
            onChange={(e) => set({ enabled: e.target.checked })} />
          <Toggle label="Raise alerts" id="observe-alerts" checked={draft.alerts} disabled={locked}
            onChange={(e) => set({ alerts: e.target.checked })} />
        </div>
        <p className="observe-note">
          A disabled target stays listed but is not scraped. With alerts off its metrics are still collected, but the alert
          rules skip it, which suits a host that is down on purpose.
        </p>
        {needsSecret && (
          <p className="observe-note">
            {initial
              ? 'Changing the kind, address or login removes the stored credential; store it again after saving.'
              : 'The credential is stored on the target’s row once the target is added.'}
          </p>
        )}

        <div className="save-bar">
          {error && <p role="alert">{error}</p>}
          <Button type="submit" variant="primary" busy={pending} disabled={locked}>
            {initial ? 'Save target' : 'Add target'}
          </Button>
          {initial && <Button variant="ghost" onClick={onCancel}>Cancel</Button>}
        </div>
      </form>
    </Panel>
  )
}

/** The default interval, and Sync now: write the scrape files at once instead of after the next change. */
function ScrapePanel({ settings, onSaved }: { settings: Group; onSaved: () => void }) {
  const current = settings.values.scrape_interval_s
  const locked = settings.read_only.includes('scrape_interval_s')
  const [seconds, setSeconds] = useState(String(current))
  const [problem, setProblem] = useState<string | null>(null)
  const [saved, setSaved] = useState(false)
  const [synced, setSynced] = useState<Schemas['ObserveSyncQueued'] | null>(null)
  const save = useAction()
  const sync = useAction()

  const saveInterval = () =>
    save.run(async () => {
      const n = Number(seconds)
      if (!Number.isInteger(n) || n < 15 || n > 3600) {
        setProblem('Between 15 and 3600 seconds.')
        return
      }
      setProblem(null)
      if (n !== current) await api('/api/settings/observe', { method: 'PUT', body: { scrape_interval_s: n } })
      setSaved(true)
      onSaved()
    })

  const syncNow = () => {
    setSynced(null)
    return sync.run(async () => { setSynced(await post<Schemas['ObserveSyncQueued']>('/api/observe/sync')) })
  }

  return (
    <Panel title="Scraping">
      <form className="nu-form" noValidate onSubmit={(e) => { e.preventDefault(); void saveInterval() }}>
        <Field label="Default scrape interval (seconds)" id="observe-interval"
          help={locked ? settings.read_only_reasons.scrape_interval_s
            : 'How often each target is read, unless it sets its own. Between 15 and 3600.'}
          error={problem ?? fieldMessage(save.failure, 'scrape_interval_s')}>
          <Input type="number" min={15} max={3600} inputMode="numeric" value={seconds} disabled={locked}
            onChange={(e) => { setSeconds(e.target.value); setSaved(false); setProblem(null) }} />
        </Field>
        <div className="save-bar">
          {save.error && <p role="alert">{save.error}</p>}
          {saved && <p role="status">Saved.</p>}
          <Button type="submit" variant="primary" busy={save.pending} disabled={locked}>Save interval</Button>
        </div>
      </form>
      <p className="observe-note">
        StackHull updates the scrape files after every change. Sync now does it again on demand.
      </p>
      <div className="actions row">
        <Button busy={sync.pending} onClick={() => void syncNow()}>Sync now</Button>
        {sync.error && <p role="alert">{sync.error}</p>}
        {synced?.queued && (
          <p role="status">
            Sync queued{synced.job_id != null && <>{' as '}<Link to={`/jobs/${synced.job_id}`}>{`job ${synced.job_id}`}</Link></>}.
          </p>
        )}
        {synced && !synced.queued && <p role="status">A sync is already queued.</p>}
      </div>
    </Panel>
  )
}
