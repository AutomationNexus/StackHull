import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router'
import { api, fieldMessage, post, type Schemas } from '../../api/client'
import { useAction } from '../../api/useAction'
import { useApi } from '../../api/useApi'
import { useReloadEvery } from '../../hooks/useReloadEvery'
import { HealthBadge } from '../../components/observe/HealthBadge'
import { AgentConfigPanel } from '../../components/observe/AgentConfigPanel'
import { MintTokenDialog } from '../../components/observe/MintTokenDialog'
import { clearMintCutOff, mintsCutOff } from '../../components/observe/mintGuard'
import { Alert } from '../../components/ui/Alert'
import { Badge } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { EmptyState } from '../../components/ui/EmptyState'
import { Field, Input, Select, Toggle } from '../../components/ui/Field'
import { PageHeader } from '../../components/ui/PageHeader'
import { Panel } from '../../components/ui/Panel'
import {
  DEFAULT_SILENT_S, EMPTY_DRAFT, FLEET_POLL_MS, KIND_LABEL, STATUS_CHIP, agentOf, baseUrlError, draftErrors, draftOf, healthChip, patchOf,
  awaitsFirstPush, shownStatus, toggleOf, type AgentRow, type Draft, type Kind,
} from '../../lib/observe'
import { ago, when } from '../dashboard/format'

type Group = Schemas['ObserveSettingsResponse']
type Federation = Schemas['FederationSettingsResponse']
type Role = Federation['values']['role']
type Push = Schemas['PushStatus']
type Token = Schemas['AgentToken']

const NO_ROWS: AgentRow[] = []
const KIND_HELP: Record<Kind, string> = {
  node: 'A host outside StackHull, such as a Proxmox node, running its own Alloy.',
  site: 'Another StackHull site: its Alloy pushes that site’s metrics and logs.',
}
const ROLE_OPTIONS: { value: Role; label: string }[] = [
  { value: 'off', label: 'Standalone' },
  { value: 'hub', label: 'Hub (agents push to this install)' },
  { value: 'spoke', label: 'Spoke (this install pushes to a hub)' },
]
const ROLE_HELP: Record<Role, string> = {
  off: 'Nothing is pushed to or from other installs. Metrics stay on this host.',
  hub: 'Accepts pushes from the agents listed below and keeps their metrics and logs for the Fleet view.',
  spoke: 'Pushes this install’s metrics and logs to one hub, with a push token that hub minted.',
}
/** The retention a host keeps when nothing is set: a hub keeps longer than a host that only pushes. */
const RETENTION_DEFAULT: Record<'hub' | 'other', { metrics: number; logs: number }> = {
  hub: { metrics: 90, logs: 30 }, other: { metrics: 15, logs: 14 },
}
const RETENTION_MAX = 3650

/** Said wherever push tokens are held back, so every mention of one reads the same. */
const NO_RECEIVER = 'Agents can be registered now; push tokens become available when the push receiver ships.'
const NO_RECEIVER_TIP = 'Push tokens become available when the push receiver ships.'

const NOTICE_ID = 'observe-receiver-notice'
const REFRESH_ON_FOCUS = { focusRefresh: true } as const
const agentPath = (id: string) => `/api/observe/agents/${encodeURIComponent(id)}`

/**
 * Settings → Observe: this install's role in push observability, and, on a hub, the agents that push to it. An
 * agent is a host or another site; each holds push tokens minted here (shown once, only a hash is kept). A spoke
 * names its hub and keeps its own push token in the secret store, reported only as stored or missing.
 */
export function Observe() {
  const settings = useApi<Group>('/api/settings/observe')
  const federation = useApi<Federation>('/api/settings/federation')
  const push = useApi<Push>('/api/observe/push')
  // Status and health are the hub's measurement of the last minutes, so the list is read again, as Fleet's is.
  const agents = useApi<AgentRow[]>('/api/observe/agents', REFRESH_ON_FOCUS)
  const [editing, setEditing] = useState<string | null>(null)
  // The agent is copied in when the dialog opens: the dialog (and a token it may be showing) must not vanish with a row.
  const [minting, setMinting] = useState<{ id: string; name: string } | null>(null)
  const [formKey, setFormKey] = useState(0)
  const [version, setVersion] = useState(0)
  const [flash, setFlash] = useState<string | null>(null)
  // Agents whose token mint was cut off by leaving this page: the token may never have been shown. Read once on arrival.
  const [cutOff, setCutOff] = useState<string[]>(() => mintsCutOff())

  const rows = agents.data ?? NO_ROWS
  const role = push.data?.role ?? federation.data?.values.role ?? 'off'
  const isHub = role === 'hub'
  // Held back until the hub says its receiver is there: a token minted before then could be stored but never used.
  const receiverReady = push.data?.receiver_ready === true
  const known = !agents.error // a failed refresh leaves the last list on screen, but nobody can vouch for its status
  const silentS = settings.data?.values.agent_silent_s ?? DEFAULT_SILENT_S
  const nameOf = (id: string) => rows.find((r) => r.agent.id === id)?.agent.name ?? id
  const editingRow = editing ? rows.find((r) => r.agent.id === editing) : undefined

  useReloadEvery(agents.reload, agents.fetching, FLEET_POLL_MS)

  const refresh = () => { agents.reload(); push.reload(); setVersion((v) => v + 1) }
  const openForm = (id: string | null) => { setEditing(id); setFormKey((k) => k + 1); setFlash(null) }
  const saved = (message: string) => { refresh(); setEditing(null); setFormKey((k) => k + 1); setFlash(message) }
  const dismissCutOff = (id: string) => { clearMintCutOff(id); setCutOff((c) => c.filter((x) => x !== id)) }
  const remove = async (id: string) => {
    const label = nameOf(id)
    await api(agentPath(id), { method: 'DELETE' })
    dismissCutOff(id) // its tokens are revoked with it: a notice about one it never shows would only linger
    if (editing === id) openForm(null)
    refresh()
    setFlash(`Removed ${label}.`)
  }
  const roleSaved = () => { federation.reload(); push.reload(); agents.reload(); setFlash(null) }

  return (
    <div className="stack nu-page observe-page">
      <PageHeader title="Observe"
        summary="Push observability: a hub receives metrics and logs from the agents you register, and a spoke pushes its own to a hub." />
      {settings.error && <p role="alert">{settings.error}</p>}
      {federation.error && <p role="alert">{federation.error}</p>}
      {push.error && <p role="alert">{push.error}</p>}
      {federation.data ? (
        <RolePanel federation={federation.data} push={push.data} receiverReady={receiverReady} onSaved={roleSaved} />
      ) : !federation.error && <Panel title="Role" loading>{null}</Panel>}

      {settings.data ? (
        <>
          {!receiverReady && !push.loading && (
            <Alert tone="info"><span id={NOTICE_ID}>{NO_RECEIVER}</span></Alert>
          )}
          {(isHub || rows.length > 0) && (
            <Panel title="Agents">
              {agents.error && (
                <p role="alert">{`${agents.error} The list below is the last one received; its status is shown as unknown.`}</p>
              )}
              <p role="status">{flash}</p>
              {rows.filter((r) => cutOff.includes(r.agent.id)).map((r) => (
                <div key={r.agent.id} className="observe-cutoff">
                  <Alert tone="warn">
                    {`The push token for ${r.agent.name} may have been lost: you left this page while it was being minted, or before you had copied it. If you did not copy it, revoke the newest token under Tokens and mint another.`}
                  </Alert>
                  <div className="actions row">
                    <Button size="sm" disabled={!receiverReady} aria-label={`Mint another token for ${r.agent.name}`}
                      aria-describedby={receiverReady ? undefined : NOTICE_ID}
                      onClick={() => setMinting({ id: r.agent.id, name: r.agent.name })}>Mint another</Button>
                    <Button size="sm" variant="ghost" aria-label={`Dismiss the notice for ${r.agent.name}`}
                      onClick={() => dismissCutOff(r.agent.id)}>Dismiss</Button>
                  </div>
                </div>
              ))}
              {rows.length === 0 ? (
                <EmptyState title="No agents yet">
                  {receiverReady
                    ? 'Add an agent below, then mint its push token. Nothing is received until an agent holds a token.'
                    : 'Add an agent below. Nothing is received until the push receiver ships and an agent holds a token.'}
                </EmptyState>
              ) : (
                <ul className="nu-list" aria-label="Observe agents">
                  {rows.map((r) => (
                    <AgentItem key={r.agent.id} row={r} known={known} receiverReady={receiverReady} isHub={isHub}
                      version={version} onEdit={() => openForm(r.agent.id)}
                      onMint={() => setMinting({ id: r.agent.id, name: r.agent.name })}
                      onRemove={() => remove(r.agent.id)} onChanged={refresh} />
                  ))}
                </ul>
              )}
              <p className="observe-note">
                {`An expected agent that has not pushed for ${silentS} s reads as silent.`}
                {receiverReady && ' A token is shown once when it is minted; only its hash is kept.'}
              </p>
            </Panel>
          )}
          {isHub || editingRow ? (
            <AgentForm key={formKey} rows={rows} initial={editingRow?.agent} receiverReady={receiverReady}
              onSaved={saved} onCancel={() => openForm(null)} />
          ) : (
            <Alert tone="info">
              Only a hub registers agents or mints push tokens. Set this install’s role to hub above to add one.
            </Alert>
          )}
          <RetentionPanel settings={settings.data} role={role} onSaved={settings.reload} />
          <SyncPanel />
        </>
      ) : !settings.error && <Panel title="Agents" loading>{null}</Panel>}
      {minting && receiverReady && (
        <MintTokenDialog agent={minting} onClose={() => setMinting(null)}
          onMinted={() => { dismissCutOff(minting.id); refresh() }} />
      )}
    </div>
  )
}

/** This install's role; a spoke also names its hub and says whether its push token is stored. */
function RolePanel({ federation, push, receiverReady, onSaved }: {
  federation: Federation
  push?: Push
  receiverReady: boolean
  onSaved: () => void
}) {
  const current = federation.values
  const locked = federation.read_only.includes('role')
  const [role, setRole] = useState<Role>(current.role)
  const [hubUrl, setHubUrl] = useState(current.hub_url ?? '')
  const [pushLogs, setPushLogs] = useState(current.push_logs)
  const [problem, setProblem] = useState<string | null>(null)
  const [done, setDone] = useState(false)
  const save = useAction()

  const submit = () =>
    save.run(async () => {
      const bad = role === 'spoke' ? baseUrlError(hubUrl, 'A spoke') : undefined
      setProblem(bad ?? null)
      if (bad) return
      await api('/api/settings/federation', {
        method: 'PUT',
        body: role === 'spoke' ? { role, hub_url: hubUrl.trim(), push_logs: pushLogs } : { role },
      })
      setDone(true)
      onSaved()
    })

  const touch = () => { setDone(false); setProblem(null) }

  return (
    <Panel title="Role">
      <form className="nu-form" noValidate onSubmit={(e) => { e.preventDefault(); void submit() }}>
        <div className="observe-grid">
          <Field label="Role" id="observe-role-select" help={ROLE_HELP[role]}
            error={fieldMessage(save.failure, 'role')}>
            <Select value={role} disabled={locked} options={ROLE_OPTIONS}
              onChange={(e) => { setRole(e.target.value as Role); touch() }} />
          </Field>
          {role === 'spoke' && (
            <Field label="Hub URL" id="observe-hub-url"
              help="The hub’s address as this install reaches it: https://host[:port], no path."
              error={problem ?? fieldMessage(save.failure, 'hub_url')}>
              <Input value={hubUrl} inputMode="url" placeholder="https://hub.example.com" disabled={locked}
                onChange={(e) => { setHubUrl(e.target.value); touch() }} />
            </Field>
          )}
        </div>
        {role === 'spoke' && (
          <div className="observe-toggles">
            <Toggle label="Push logs as well as metrics" id="observe-push-logs" checked={pushLogs} disabled={locked}
              onChange={(e) => { setPushLogs(e.target.checked); touch() }} />
          </div>
        )}
        <div className="save-bar">
          {save.error && <p role="alert">{save.error}</p>}
          {done && <p role="status">Saved.</p>}
          <Button type="submit" variant="primary" busy={save.pending} disabled={locked}>Save role</Button>
        </div>
      </form>
      {current.role === 'spoke' && push && (
        <div className="observe-credential">
          <p className="nu-meta">
            {push.token_present
              ? <Badge tone="ok" dot>push token stored</Badge>
              : <Badge tone="warn" dot>no push token</Badge>}
          </p>
          {!push.token_present && receiverReady && (
            <p className="observe-note">
              On the hub, add this install as an agent in this page and mint its push token (or run{' '}
              <code>hull observe agent token mint &lt;id&gt;</code> there). Store the value on this host with{' '}
              <code>hull federation push-token set</code>; the panel cannot take it, and shows only whether it is stored.
            </p>
          )}
          {!push.token_present && !receiverReady && (
            <p className="observe-note">
              This install pushes nothing yet: push tokens become available when the push receiver ships, so there
              is no token to store.
            </p>
          )}
        </div>
      )}
    </Panel>
  )
}

/** One agent: what it is, what its last push says, and its Edit, Mint token, Tokens and Remove. */
function AgentItem({ row, known, receiverReady, isHub, version, onEdit, onMint, onRemove, onChanged }: {
  row: AgentRow
  /** False when the list could not be refreshed: the status is then unknown, never the last one. */
  known: boolean
  receiverReady: boolean
  isHub: boolean
  version: number
  onEdit: () => void
  onMint: () => void
  onRemove: () => Promise<void>
  onChanged: () => void
}) {
  const a = row.agent
  const [confirming, setConfirming] = useState(false)
  const [tokens, setTokens] = useState(false)
  const [config, setConfig] = useState(false)
  const removal = useAction()
  const toggle = useAction()
  const expected = a.expected ?? true
  const toggleBody = toggleOf(a)
  const toggleText = toggleBody.expected ? 'Enable' : 'Disable'
  const toggleTitle = awaitsFirstPush(a)
    ? 'Keep it listed but never alert on it, even after its first push'
    : expected ? 'Keep it listed but stop alerting on it' : 'Alert on it again'
  // The server settles the status and health (a disabled or token-less agent never reads as pushing or healthy,
  // whatever its last push); this page only names them, and says unknown when the list could not be refreshed.
  const chip = STATUS_CHIP[shownStatus(row, known)]
  const health = healthChip(row, known)
  const configId = `observe-config-${a.id}`
  const tokensId = `observe-tokens-${a.id}`

  return (
    <li className="nu-row" data-enabled={expected}>
      <div className="nu-head">
        <strong className="nu-name">{a.name}</strong>
        <Badge>{KIND_LABEL[a.kind]}</Badge>
        <Badge tone={chip.tone} dot>{chip.text}</Badge>
        <HealthBadge chip={health} />
        <Badge tone={row.live_count > 0 ? 'ok' : 'warn'}>
          {`${row.live_count} live ${row.live_count === 1 ? 'token' : 'tokens'}`}
        </Badge>
      </div>
      <p className="nu-meta muted">
        {`id ${a.id} · site ${a.site}`}
        {a.ingest_url && <> · <span className="observe-address">{a.ingest_url}</span></>}
      </p>
      <p className="nu-meta">
        {row.last_push_at
          ? <>Last push <time dateTime={row.last_push_at} title={when(row.last_push_at)}>{ago(row.last_push_at) || when(row.last_push_at)}</time></>
          : 'Never pushed'}
      </p>
      {row.last_error && <p className="nu-meta" title={row.last_error}>{`Last rejection: ${row.last_error}`}</p>}
      <div className="actions row">
        <Button size="sm" aria-label={`Edit ${a.name}`} onClick={onEdit}>Edit</Button>
        <Button size="sm" aria-label={`Mint token for ${a.name}`} disabled={!receiverReady}
          aria-describedby={receiverReady ? undefined : NOTICE_ID} title={receiverReady ? undefined : NO_RECEIVER_TIP}
          onClick={onMint}>Mint token</Button>
        <Button size="sm" variant="ghost" aria-label={`Tokens of ${a.name}`} aria-expanded={tokens}
          aria-controls={tokensId} onClick={() => setTokens((t) => !t)}>Tokens</Button>
        {isHub && (
          <Button size="sm" variant="ghost" aria-label={`Config of ${a.name}`} aria-expanded={config}
            aria-controls={configId} onClick={() => setConfig((c) => !c)}>Config</Button>
        )}
        <Button size="sm" variant="ghost" busy={toggle.pending} aria-label={`${toggleText} ${a.name}`}
          title={toggleTitle}
          onClick={() => void toggle.run(async () => {
            await api(agentPath(a.id), { method: 'PATCH', body: toggleBody })
            onChanged()
          })}>{toggleText}</Button>
        <Button size="sm" variant="danger" aria-label={`Remove ${a.name}`}
          onClick={() => setConfirming(true)}>Remove</Button>
      </div>
      {toggle.error && <p role="alert">{toggle.error}</p>}
      {config && isHub && <AgentConfigPanel key={version} id={configId} agent={a} />}
      {tokens && <TokenList key={version} id={tokensId} agent={a} receiverReady={receiverReady} onChanged={onChanged} />}
      {confirming && (
        <div className="nu-confirm" role="alertdialog" aria-label={`Remove ${a.name}?`}>
          <p>{`Remove ${a.name}? Its ${row.live_count} live ${row.live_count === 1 ? 'token is' : 'tokens are'} revoked at once and it can no longer push.`}</p>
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

/** One agent's tokens by id and date, never a value; a live one can be revoked. */
function TokenList({ id, agent, receiverReady, onChanged }: {
  id: string
  agent: AgentRow['agent']
  receiverReady: boolean
  onChanged: () => void
}) {
  const list = useApi<Token[]>(`${agentPath(agent.id)}/tokens`)
  const [revoking, setRevoking] = useState<number | null>(null)
  const revoke = useAction()

  return (
    <div id={id} className="observe-tokens">
      {list.error && <p role="alert">{list.error}</p>}
      {list.data && list.data.length === 0 && <p className="nu-meta muted">{receiverReady ? 'No tokens yet. Mint one to let this agent push.' : 'No tokens yet.'}</p>}
      {list.data && list.data.length > 0 && (
        <ul className="nu-list" aria-label={`Tokens of ${agent.name}`}>
          {list.data.map((t) => (
            <li key={t.id} className="observe-token">
              <span>{`Token ${t.id}`}</span>
              <Badge tone={t.live ? 'ok' : undefined}>{t.live ? 'live' : 'revoked'}</Badge>
              <span className="muted">
                {`created ${when(t.created_at)}`}{t.revoked_at ? `, revoked ${when(t.revoked_at)}` : ''}
              </span>
              {t.live && (revoking === t.id ? (
                <span className="actions row">
                  <Button size="sm" variant="danger" busy={revoke.pending} aria-label={`Confirm revoke token ${t.id}`}
                    onClick={() => void revoke.run(async () => {
                      await api(`${agentPath(agent.id)}/tokens/${t.id}`, { method: 'DELETE' })
                      setRevoking(null)
                      onChanged()
                    })}>Confirm revoke</Button>
                  <Button size="sm" variant="ghost" onClick={() => setRevoking(null)}>Keep</Button>
                </span>
              ) : (
                <Button size="sm" variant="danger" aria-label={`Revoke token ${t.id} of ${agent.name}`}
                  onClick={() => setRevoking(t.id)}>Revoke</Button>
              ))}
            </li>
          ))}
        </ul>
      )}
      {revoke.error && <p role="alert">{revoke.error}</p>}
    </div>
  )
}

/** The add form, or the edit form of one agent. An agent keeps its id: the id is the `agent` label on its samples. */
function AgentForm({ rows, initial, receiverReady, onSaved, onCancel }: {
  rows: AgentRow[]
  initial?: AgentRow['agent']
  receiverReady: boolean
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

  const submit = () =>
    run(async () => {
      const taken = new Set(rows.filter((r) => r.agent.id !== initial?.id).map((r) => r.agent.id))
      const found = draftErrors(draft, taken)
      setErrors(found)
      if (Object.keys(found).length) return
      if (initial) {
        await api(agentPath(initial.id), { method: 'PATCH', body: patchOf(draft) })
      } else {
        await api('/api/observe/agents', { method: 'POST', body: agentOf(draft) })
      }
      onSaved(`${initial ? 'Saved' : 'Added'} ${draft.name.trim()}.`)
    })

  return (
    <Panel title={initial ? `Edit ${initial.name}` : 'Add an agent'}>
      <form className="nu-form" noValidate onSubmit={(e) => { e.preventDefault(); void submit() }}>
        <div className="observe-grid">
          <Field label="Agent id" id="observe-agent-id"
            help={initial ? 'The id labels every sample the agent pushes, so it cannot change.'
              : '1-32 lowercase letters, digits or interior hyphens. It labels every sample the agent pushes.'}
            error={message('id', 'id')}>
            <Input value={draft.id} placeholder="pve-a" disabled={Boolean(initial)}
              onChange={(e) => set({ id: e.target.value.toLowerCase() })} />
          </Field>
          <Field label="Name" id="observe-agent-name" help="What people read instead of the id." error={message('name', 'name')}>
            <Input ref={first} value={draft.name} placeholder="Proxmox node A"
              onChange={(e) => set({ name: e.target.value })} />
          </Field>
          <Field label="Kind" id="observe-agent-kind" help={KIND_HELP[draft.kind]} error={message('kind', 'kind')}>
            <Select value={draft.kind}
              options={[{ value: 'node', label: KIND_LABEL.node }, { value: 'site', label: KIND_LABEL.site }]}
              onChange={(e) => set({ kind: e.target.value as Kind })} />
          </Field>
          <Field label="Site" id="observe-agent-site"
            help="The site label on every sample from this agent. Empty uses the agent id."
            error={message('site', 'site')}>
            <Input value={draft.site} placeholder="home" onChange={(e) => set({ site: e.target.value.toLowerCase() })} />
          </Field>
          <Field label="Ingest URL" id="observe-agent-ingest"
            help="Optional. The hub address this agent pushes to, when it is not the hub’s usual one."
            error={message('ingestUrl', 'ingest_url')}>
            <Input value={draft.ingestUrl} inputMode="url" placeholder="https://hub.example.com"
              onChange={(e) => set({ ingestUrl: e.target.value })} />
          </Field>
        </div>
        <div className="observe-toggles">
          <Toggle label="Expected to push" id="observe-agent-expected" checked={draft.expected}
            onChange={(e) => set({ expected: e.target.checked })} />
        </div>
        <p className="observe-note">
          An agent that is not expected is disabled: it stays listed but is never alerted on, which suits a host that
          is down on purpose. {initial ? 'Its scrapes and probes are left as they are.'
            : `A new agent has no token${receiverReady ? ' until you mint one' : ' yet'}.`}
        </p>
        <div className="save-bar">
          {error && <p role="alert">{error}</p>}
          <Button type="submit" variant="primary" busy={pending}>
            {initial ? 'Save agent' : 'Add agent'}
          </Button>
          {initial && <Button variant="ghost" onClick={onCancel}>Cancel</Button>}
        </div>
      </form>
    </Panel>
  )
}

/** How long this host keeps metrics and logs; empty keeps the role's default. */
function RetentionPanel({ settings, role, onSaved }: { settings: Group; role: string; onSaved: () => void }) {
  const kept = RETENTION_DEFAULT[role === 'hub' ? 'hub' : 'other']
  const locked = settings.read_only.includes('retention_metrics_days') || settings.read_only.includes('retention_logs_days')
  const [metrics, setMetrics] = useState(settings.values.retention_metrics_days?.toString() ?? '')
  const [logs, setLogs] = useState(settings.values.retention_logs_days?.toString() ?? '')
  const [problems, setProblems] = useState<Record<string, string>>({})
  const [done, setDone] = useState(false)
  const save = useAction()

  const parse = (text: string): number | null | undefined => {
    if (text.trim() === '') return null // empty = the role's default
    const n = Number(text)
    return Number.isInteger(n) && n >= 1 && n <= RETENTION_MAX ? n : undefined
  }

  const submit = () =>
    save.run(async () => {
      const m = parse(metrics)
      const l = parse(logs)
      const found: Record<string, string> = {}
      if (m === undefined) found.metrics = `A whole number of days, 1 to ${RETENTION_MAX}.`
      if (l === undefined) found.logs = `A whole number of days, 1 to ${RETENTION_MAX}.`
      setProblems(found)
      if (Object.keys(found).length) return
      await api('/api/settings/observe', { method: 'PUT', body: { retention_metrics_days: m, retention_logs_days: l } })
      setDone(true)
      onSaved()
    })

  const edit = (set: (v: string) => void) => (e: { target: { value: string } }) => { set(e.target.value); setDone(false); setProblems({}) }

  return (
    <Panel title="Retention">
      <form className="nu-form" noValidate onSubmit={(e) => { e.preventDefault(); void submit() }}>
        <div className="observe-grid">
          <Field label="Keep metrics (days)" id="observe-retention-metrics"
            help={`Empty keeps the default for this role: ${kept.metrics} days.`}
            error={problems.metrics ?? fieldMessage(save.failure, 'retention_metrics_days')}>
            <Input type="number" min={1} max={RETENTION_MAX} inputMode="numeric" value={metrics} disabled={locked}
              placeholder={String(kept.metrics)} onChange={edit(setMetrics)} />
          </Field>
          <Field label="Keep logs (days)" id="observe-retention-logs"
            help={`Empty keeps the default for this role: ${kept.logs} days.`}
            error={problems.logs ?? fieldMessage(save.failure, 'retention_logs_days')}>
            <Input type="number" min={1} max={RETENTION_MAX} inputMode="numeric" value={logs} disabled={locked}
              placeholder={String(kept.logs)} onChange={edit(setLogs)} />
          </Field>
        </div>
        <div className="save-bar">
          {save.error && <p role="alert">{save.error}</p>}
          {done && <p role="status">Saved.</p>}
          <Button type="submit" variant="primary" busy={save.pending} disabled={locked}>Save retention</Button>
        </div>
      </form>
      <p className="observe-note">
        {`A hub keeps ${RETENTION_DEFAULT.hub.metrics} days of metrics and ${RETENTION_DEFAULT.hub.logs} of logs; any other host keeps ${RETENTION_DEFAULT.other.metrics} and ${RETENTION_DEFAULT.other.logs}. A value set here wins for any role.`}
      </p>
    </Panel>
  )
}

/** Sync now: write the Observe stack's scrape files and alert rules at once instead of after the next change. */
function SyncPanel() {
  const [synced, setSynced] = useState<Schemas['ObserveSyncQueued'] | null>(null)
  const sync = useAction()
  const syncNow = () => {
    setSynced(null)
    return sync.run(async () => { setSynced(await post<Schemas['ObserveSyncQueued']>('/api/observe/sync')) })
  }
  return (
    <Panel title="Sync">
      <p className="observe-note">
        StackHull updates the Observe stack’s files after every change. Sync now does it again on demand.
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
