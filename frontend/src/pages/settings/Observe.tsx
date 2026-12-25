import { useMemo, useState } from 'react'
import { Link } from 'react-router'
import { api, post, type Schemas } from '../../api/client'
import { useAction } from '../../api/useAction'
import { useApi } from '../../api/useApi'
import { useReloadEvery } from '../../hooks/useReloadEvery'
import { HealthBadge } from '../../components/observe/HealthBadge'
import { AgentDialog } from '../../components/observe/AgentDialog'
import { LegacyCredentials } from '../../components/observe/LegacyCredentials'
import { TextSetting } from '../../components/settings/TextSetting'
import { AgentConfigPanel } from '../../components/observe/AgentConfigPanel'
import { MintTokenDialog } from '../../components/observe/MintTokenDialog'
import { clearMintCutOff, mintsCutOff } from '../../components/observe/mintGuard'
import { Alert } from '../../components/ui/Alert'
import { Badge } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { ChoiceCards } from '../../components/ui/ChoiceCards'
import { ConfirmDialog } from '../../components/ui/ConfirmDialog'
import { EmptyState } from '../../components/ui/EmptyState'
import { Toggle } from '../../components/ui/Field'
import { PageHeader } from '../../components/ui/PageHeader'
import { LockedValue } from '../../components/ui/LockedValue'
import { Panel } from '../../components/ui/Panel'
import { RelativeTime } from '../../components/ui/RelativeTime'
import { SettingsForm } from '../../components/ui/SaveBar'
import { SettingRow } from '../../components/ui/SettingRow'
import { useSettingsForm } from '../../hooks/useSettingsForm'
import { useSettledPair } from '../../hooks/useSettledPair'
import {
  DEFAULT_SILENT_S, FLEET_POLL_MS, KIND_LABEL, STATUS_CHIP, agentPath, awaitsFirstPush, baseUrlError, healthChip, shownStatus,
  toggleOf, type AgentRow,
} from '../../lib/observe'
import { when } from '../dashboard/format'

type Group = Schemas['ObserveSettingsResponse']
type Federation = Schemas['FederationSettingsResponse']
type Role = Federation['values']['role']
type Push = Schemas['PushStatus']
type Token = Schemas['AgentToken']

const NO_ROWS: AgentRow[] = []
const ROLES: { value: Role; label: string; help: string }[] = [
  { value: 'off', label: 'Standalone', help: 'Nothing is pushed to or from other installs. Metrics stay on this host.' },
  { value: 'hub', label: 'Hub', help: 'Agents push to this install. It keeps their metrics and logs for the Fleet view.' },
  { value: 'spoke', label: 'Spoke', help: 'This install pushes its metrics and logs to one hub, with a push token that hub minted.' },
]
/** The retention a host keeps when nothing is set: a hub keeps longer than a host that only pushes. */
const RETENTION_DEFAULT: Record<'hub' | 'other', { metrics: number; logs: number }> = {
  hub: { metrics: 90, logs: 30 }, other: { metrics: 15, logs: 14 },
}
const RETENTION_MAX = 3650
// core/settings.py: ObserveSettings
const SILENT_MIN = 60
const SILENT_MAX = 86400
const INGEST_HOSTS_MAX = 16

/** Said wherever push tokens are held back, so every mention of one reads the same. */
const NO_RECEIVER = 'Agents can be registered now; push tokens become available when the push receiver ships.'
const NO_RECEIVER_TIP = 'Push tokens become available when the push receiver ships.'

const NOTICE_ID = 'observe-receiver-notice'
const REFRESH_ON_FOCUS = { focusRefresh: true } as const

/**
 * Settings → Observe: this install's role in push observability, and, on a hub, the agents that push to it. An
 * agent is a host or another site; each holds push tokens minted here (shown once, only a hash is kept). A spoke
 * names its hub and keeps its own push token in the secret store, reported only as stored or missing.
 */
export function Observe() {
  const settings = useApi<Group>('/api/settings/observe')
  const federation = useApi<Federation>('/api/settings/federation')
  const [formSettings, formFederation] = useSettledPair(settings, federation)
  const push = useApi<Push>('/api/observe/push')
  // Status and health are the hub's measurement of the last minutes, so the list is read again, as Fleet's is.
  const agents = useApi<AgentRow[]>('/api/observe/agents', REFRESH_ON_FOCUS)
  // An agent's id, or 'new': no agent can have a dialog of its own while another is open.
  const [editing, setEditing] = useState<AgentRow['agent'] | 'new' | null>(null)
  // The agent is copied in when the dialog opens: the dialog (and a token it may be showing) must not vanish with a row.
  const [minting, setMinting] = useState<{ id: string; name: string } | null>(null)
  const [removing, setRemoving] = useState<AgentRow | null>(null)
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

  useReloadEvery(agents.reload, agents.fetching, FLEET_POLL_MS)

  const refresh = () => { agents.reload(); push.reload(); setVersion((v) => v + 1) }
  const openForm = (which: AgentRow['agent'] | 'new') => { setEditing(which); setFlash(null) }
  const saved = (message: string) => { refresh(); setEditing(null); setFlash(message) }
  const dismissCutOff = (id: string) => { clearMintCutOff(id); setCutOff((c) => c.filter((x) => x !== id)) }
  const remove = async (row: AgentRow) => {
    await api(agentPath(row.agent.id), { method: 'DELETE' })
    dismissCutOff(row.agent.id) // its tokens are revoked with it: a notice about one it never shows would only linger
    setRemoving(null)
    refresh()
    setFlash(`Removed ${row.agent.name}.`)
  }
  const settingsSaved = () => { settings.reload(); federation.reload(); push.reload(); agents.reload(); setFlash(null) }
  const settled = (settings.data || settings.error) && (federation.data || federation.error)

  return (
    <div className="stack nu-page observe-page">
      <PageHeader title="Observe"
        summary="Push observability: a hub receives metrics and logs from the agents you register, and a spoke pushes its own to a hub." />
      {settings.error && <p role="alert">{settings.error}</p>}
      {federation.error && <p role="alert">{federation.error}</p>}
      {push.error && <p role="alert">{push.error}</p>}
      {settings.data && (isHub || rows.length > 0) && (
        <>
          {!receiverReady && !push.loading && (
            <Alert tone="info"><span id={NOTICE_ID}>{NO_RECEIVER}</span></Alert>
          )}
            <Panel title="Agents" id="agents" actions={isHub && <Button variant="primary" onClick={() => openForm('new')}>Add agent</Button>}>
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
                    ? 'Add an agent, then mint its push token. Nothing is received until an agent holds a token.'
                    : 'Add an agent. Nothing is received until the push receiver ships and an agent holds a token.'}
                </EmptyState>
              ) : (
                <ul className="nu-list" aria-label="Observe agents">
                  {rows.map((r) => (
                    <AgentItem key={r.agent.id} row={r} known={known} receiverReady={receiverReady} isHub={isHub}
                      version={version} onEdit={() => openForm(r.agent)}
                      onMint={() => setMinting({ id: r.agent.id, name: r.agent.name })}
                      onRemove={() => setRemoving(r)} onChanged={refresh} />
                  ))}
                </ul>
              )}
              <p className="observe-note">
                {`An expected agent that has not pushed for ${silentS} s reads as silent.`}
                {receiverReady && ' A token is shown once when it is minted; only its hash is kept.'}
              </p>
            </Panel>
        </>
      )}
      {formSettings || formFederation ? (
        <ObserveForm settings={formSettings} federation={formFederation} push={push.data} receiverReady={receiverReady} onSaved={settingsSaved} />
      ) : !settled && <Panel title="Role" loading>{null}</Panel>}
      {settings.data && (
        <>
          {!isHub && !push.loading && (
            <Alert tone="info">
              Only a hub registers agents or mints push tokens. Set this install’s role to hub above to add one.
            </Alert>
          )}
          <SyncPanel />
          <LegacyCredentials />
        </>
      )}
      {editing !== null && (
        <AgentDialog rows={rows} initial={editing === 'new' ? undefined : editing} receiverReady={receiverReady}
          onSaved={saved} onCancel={() => setEditing(null)} />
      )}
      {removing && (
        <ConfirmDialog title={`Remove ${removing.agent.name}?`} confirmLabel="Confirm remove" cancelLabel="Keep" tone="danger"
          onConfirm={() => remove(removing)} onCancel={() => setRemoving(null)}>
          {`Its ${removing.live_count} live ${removing.live_count === 1 ? 'token is' : 'tokens are'} revoked at once and it can no longer push.`}
        </ConfirmDialog>
      )}
      {minting && receiverReady && (
        <MintTokenDialog agent={minting} onClose={() => setMinting(null)}
          onMinted={() => { dismissCutOff(minting.id); refresh() }} />
      )}
    </div>
  )
}

type Values = {
  role: Role; hub_url: string; push_logs: boolean
  retention_metrics_days: string; retention_logs_days: string; agent_silent_s: string; ingest_hosts: string
}
const DEFAULTS: Partial<Values> = {
  push_logs: true, retention_metrics_days: '', retention_logs_days: '', agent_silent_s: String(DEFAULT_SILENT_S),
}
/** Only a hub shows the first two, only a spoke the others. */
const HUB_KEYS = ['ingest_hosts', 'agent_silent_s'] as const
const SPOKE_KEYS = ['hub_url', 'push_logs'] as const
const HOST = /^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?)*$/
const hostList = (text: string) => text.toLowerCase().split(/[\s,]+/).filter(Boolean)
const wholeIn = (text: string, min: number, max: number) => /^\d+$/.test(text.trim()) && Number(text) >= min && Number(text) <= max

function hostsError(text: string): string | undefined {
  const names = hostList(text)
  const bad = names.find((n) => n.length > 253 || !HOST.test(n))
  if (bad) return `${bad} is not a host name. Enter names such as ingest.example.com, without https://.`
  if (new Set(names).size !== names.length) return 'Each name can be there only once.'
  if (names.length > INGEST_HOSTS_MAX) return `At most ${INGEST_HOSTS_MAX} names.`
  return undefined
}

/** The role, what a hub listens for and how long data is kept: two groups on the server, one save bar here. */
function ObserveForm({ settings, federation, push, receiverReady, onSaved }: {
  settings?: Group
  federation?: Federation
  push?: Push
  receiverReady: boolean
  onSaved: () => void
}) {
  const saved = useMemo<Values>(() => ({
    role: federation?.values.role ?? 'off',
    hub_url: federation?.values.hub_url ?? '',
    push_logs: federation?.values.push_logs ?? true,
    retention_metrics_days: settings?.values.retention_metrics_days?.toString() ?? '',
    retention_logs_days: settings?.values.retention_logs_days?.toString() ?? '',
    agent_silent_s: String(settings?.values.agent_silent_s ?? DEFAULT_SILENT_S),
    ingest_hosts: (settings?.values.ingest_hosts ?? []).join(', '),
  }), [settings, federation])
  const fedWhy = federation?.read_only_reasons ?? {}
  const why = settings?.read_only_reasons ?? {}
  const form = useSettingsForm<Values>({
    saved,
    defaults: DEFAULTS,
    onSaved,
    hidden: (v) => [...(v.role === 'hub' ? [] : HUB_KEYS), ...(v.role === 'spoke' ? [] : SPOKE_KEYS)],
    validate: (v) => {
      const out: Partial<Record<keyof Values, string>> = {}
      const url = v.role === 'spoke' ? baseUrlError(v.hub_url, 'A spoke') : undefined
      if (url) out.hub_url = url
      for (const k of ['retention_metrics_days', 'retention_logs_days'] as const) {
        if (v[k].trim() && !wholeIn(v[k], 1, RETENTION_MAX)) out[k] = `A whole number of days, 1 to ${RETENTION_MAX}.`
      }
      if (!wholeIn(v.agent_silent_s, SILENT_MIN, SILENT_MAX)) out.agent_silent_s = `A whole number of seconds, ${SILENT_MIN} to ${SILENT_MAX}.`
      const hosts = hostsError(v.ingest_hosts)
      if (hosts) out.ingest_hosts = hosts
      return out
    },
    sections: [
      {
        id: 'role', label: 'Role', keys: ['role', 'hub_url', 'push_logs'],
        consequence: 'Changing where data goes asks for your password.',
        save: async (v) => {
          const all = v.role === 'spoke' ? { role: v.role, hub_url: v.hub_url.trim(), push_logs: v.push_logs } : { role: v.role }
          await api('/api/settings/federation', {
            method: 'PUT', body: Object.fromEntries(Object.entries(all).filter(([k]) => !federation?.read_only.includes(k))),
          })
          return v.role === 'spoke' ? { hub_url: v.hub_url.trim() } : undefined
        },
      },
      {
        id: 'observe', label: 'Receiving and retention',
        keys: ['agent_silent_s', 'ingest_hosts', 'retention_metrics_days', 'retention_logs_days'],
        consequence: (changed) => (changed.includes('ingest_hosts') ? 'An agent that pushes to a name you remove can no longer push.' : undefined),
        save: async (v, changed) => {
          const all = {
            agent_silent_s: Number(v.agent_silent_s), ingest_hosts: hostList(v.ingest_hosts),
            retention_metrics_days: v.retention_metrics_days.trim() ? Number(v.retention_metrics_days) : null,
            retention_logs_days: v.retention_logs_days.trim() ? Number(v.retention_logs_days) : null,
          }
          await api('/api/settings/observe', {
            method: 'PUT', body: Object.fromEntries(Object.entries(all).filter(([k]) => (changed as string[]).includes(k))),
          })
          // Only what was sent is saved: an edit that another role hides stays an edit.
          const kept = { ingest_hosts: all.ingest_hosts.join(', '), agent_silent_s: String(all.agent_silent_s) }
          return Object.fromEntries(Object.entries(kept).filter(([k]) => (changed as string[]).includes(k)))
        },
      },
    ],
  })
  const v = form.values
  const kept = RETENTION_DEFAULT[v.role === 'hub' ? 'hub' : 'other']
  const text = (key: 'hub_url' | 'agent_silent_s' | 'ingest_hosts' | 'retention_metrics_days' | 'retention_logs_days') =>
    ({ ...form.row(key), value: v[key], onChange: (x: string) => form.set(key, x) })

  return (
    <SettingsForm form={form} label="Observe settings">
      {federation && (
        <Panel title="Role" {...form.section('role')}>
          <SettingRow id="observe-role" label="Role" group wide {...form.row('role')} help={fedWhy.role} locked={fedWhy.role !== undefined}>
            {fedWhy.role !== undefined
              ? <LockedValue>{ROLES.find((r) => r.value === v.role)?.label}</LockedValue>
              : <ChoiceCards value={v.role} options={ROLES} onChange={(role) => form.set('role', role)} />}
          </SettingRow>
          {v.role === 'spoke' && (
            <>
              <TextSetting id="observe-hub-url" label="Hub URL" {...text('hub_url')} reason={fedWhy.hub_url} inputMode="url"
                placeholder="https://hub.example.com" help="The hub’s address as this install reaches it: https://host[:port], no path." />
              <SettingRow id="observe-push-logs" label="Push logs as well as metrics" {...form.row('push_logs')}
                help={fedWhy.push_logs} locked={fedWhy.push_logs !== undefined}>
                <Toggle checked={v.push_logs} disabled={fedWhy.push_logs !== undefined} onChange={(e) => form.set('push_logs', e.target.checked)} />
              </SettingRow>
            </>
          )}
          {federation.values.role === 'spoke' && v.role === 'spoke' && push && <PushToken push={push} receiverReady={receiverReady} />}
        </Panel>
      )}
      {settings && (
        <div className="stack" {...(({ id }) => ({ id }))(form.section('observe'))}>
          {form.section('observe').error && <Alert tone="fail">{form.section('observe').error}</Alert>}
          {v.role === 'hub' && (
            <Panel title="Receiving">
              <TextSetting id="observe-ingest-hosts" label="Ingest host names" {...text('ingest_hosts')} reason={why.ingest_hosts} spellCheck={false}
                placeholder="ingest.example.com" empty="none"
                help={`The names agents push to, separated by commas, at most ${INGEST_HOSTS_MAX}. They answer pushes only, never the panel. New agent configs use the first one.`} />
              <TextSetting id="observe-silent" label="Silent after" {...text('agent_silent_s')} reason={why.agent_silent_s} inputMode="numeric" unit="seconds"
                help="An expected agent that has not pushed for this long reads as silent and raises an alert." />
            </Panel>
          )}
          <Panel title="Retention" description={`Empty keeps the default for this role: ${kept.metrics} days of metrics and ${kept.logs} of logs.`}>
            <TextSetting id="observe-retention-metrics" label="Keep metrics (days)" {...text('retention_metrics_days')}
              reason={why.retention_metrics_days} inputMode="numeric" placeholder={String(kept.metrics)} empty={`${kept.metrics} (the default)`} />
            <TextSetting id="observe-retention-logs" label="Keep logs (days)" {...text('retention_logs_days')}
              reason={why.retention_logs_days} inputMode="numeric" placeholder={String(kept.logs)} empty={`${kept.logs} (the default)`} />
          </Panel>
        </div>
      )}
    </SettingsForm>
  )
}

/** Whether a spoke's push token is stored. The panel never takes or shows the value. */
function PushToken({ push, receiverReady }: { push: Push; receiverReady: boolean }) {
  return (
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
  onRemove: () => void
  onChanged: () => void
}) {
  const a = row.agent
  const [tokens, setTokens] = useState(false)
  const [config, setConfig] = useState(false)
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
          ? <>Last push <RelativeTime at={row.last_push_at} /></>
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
          onClick={onRemove}>Remove</Button>
      </div>
      {toggle.error && <p role="alert">{toggle.error}</p>}
      {config && isHub && <AgentConfigPanel key={version} id={configId} agent={a} />}
      {tokens && <TokenList key={version} id={tokensId} agent={a} receiverReady={receiverReady} onChanged={onChanged} />}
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

/** Sync now: write the Observe stack's scrape files and alert rules at once instead of after the next change. */
function SyncPanel() {
  const [synced, setSynced] = useState<Schemas['ObserveSyncQueued'] | null>(null)
  const sync = useAction()
  const syncNow = () => {
    setSynced(null)
    return sync.run(async () => { setSynced(await post<Schemas['ObserveSyncQueued']>('/api/observe/sync')) })
  }
  return (
    <Panel title="Sync" id="observe-sync" description="StackHull updates the Observe stack’s files after every change. Sync now does it again on demand.">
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
