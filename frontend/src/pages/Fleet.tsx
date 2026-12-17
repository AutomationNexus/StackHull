import { Link } from 'react-router'
import type { Schemas } from '../api/client'
import { useApi } from '../api/useApi'
import { Alert } from '../components/ui/Alert'
import { Badge, type Tone } from '../components/ui/Badge'
import { Button } from '../components/ui/Button'
import { EmptyState } from '../components/ui/EmptyState'
import { PageHeader } from '../components/ui/PageHeader'
import { Panel } from '../components/ui/Panel'
import { Table, type Column } from '../components/ui/Table'
import { RefreshCw } from '../components/ui/icons'
import { DEFAULT_SILENT_S, receipt, type AgentRow, type Receipt } from '../lib/observe'
import { ago, when } from './dashboard/format'

/** One legible chip per receipt state: a site that has not pushed, or has gone quiet, never reads as healthy. */
const CHIP: Record<Receipt, { tone: Tone; text: string }> = {
  ok: { tone: 'ok', text: 'pushing' },
  never: { tone: 'warn', text: 'never pushed' },
  'no-token': { tone: 'warn', text: 'no token yet' },
  silent: { tone: 'fail', text: 'silent' },
  error: { tone: 'fail', text: 'push rejected' },
}

function Status({ row, silentS }: { row: AgentRow; silentS: number }) {
  const state = receipt(row, silentS)
  const chip = CHIP[state]
  // An agent set as not expected is listed but never alerted on: its silence is neutral, never green.
  const tone = row.agent.expected === false && state !== 'ok' && state !== 'error' ? undefined : chip.tone
  return (
    <div className="fleet-status">
      <Badge tone={tone} dot>{chip.text}</Badge>
      {row.agent.expected === false && <span className="fleet-note">Not expected to push.</span>}
      {state === 'no-token' && <span className="fleet-note">Mint a push token for this site in Settings → Observe.</span>}
      {state === 'error' && row.last_error && <span className="fleet-note" title={row.last_error}>{row.last_error}</span>}
    </div>
  )
}

function columns(silentS: number): Column<AgentRow>[] {
  return [
    {
      key: 'site',
      label: 'Site',
      render: (r) => (
        <>
          <strong>{r.agent.name}</strong>
          <span className="fleet-target">{`${r.agent.site} · agent ${r.agent.id}`}</span>
        </>
      ),
    },
    { key: 'status', label: 'Status', render: (r) => <Status row={r} silentS={silentS} /> },
    {
      key: 'last_push_at',
      label: 'Last push',
      render: (r) => (r.last_push_at
        ? <time dateTime={r.last_push_at} title={when(r.last_push_at)}>{ago(r.last_push_at) || when(r.last_push_at)}</time>
        : 'never'),
    },
    { key: 'live_count', label: 'Live tokens', num: true, render: (r) => r.live_count },
  ]
}

/**
 * Overview → Fleet: one read-only row per site that pushes to this hub, from its last push. A site that has never
 * pushed, has no token, or has gone silent is never shown healthy: the chip says which. Managing the sites and their
 * tokens is Settings → Observe.
 */
export function Fleet() {
  const agents = useApi<AgentRow[]>('/api/observe/agents')
  const settings = useApi<Schemas['ObserveSettingsResponse']>('/api/settings/observe')
  const silentS = settings.data?.values.agent_silent_s ?? DEFAULT_SILENT_S
  const refresh = (
    <Button icon={<RefreshCw size={14} />} busy={agents.fetching}
      onClick={() => { agents.reload(); settings.reload() }}>Refresh</Button>
  )
  const sites = agents.data?.filter((r) => r.agent.kind === 'site')
  const summary = 'A read-only view of the sites that push their metrics to this hub.'

  return (
    <div className="stack fleet-page">
      <PageHeader title="Fleet" summary={summary} actions={refresh} />
      {agents.error && <Alert tone="fail">{agents.error}</Alert>}
      <Panel title="Sites" loading={!agents.data && !agents.error}>
        {sites && sites.length > 0 && (
          <Table columns={columns(silentS)} rows={sites} rowKey={(r) => r.agent.id} label="Fleet sites" />
        )}
        {sites?.length === 0 && (
          <EmptyState title="No sites yet"
            action={<Link className="btn btn-primary" to="/settings/observe">Add a site in Observe settings</Link>}>
            On a hub, add each site as an agent of kind Site in Settings → Observe, then mint its push token.
          </EmptyState>
        )}
      </Panel>
      <p className="muted">
        {`Each site pushes on its own schedule. One that has not pushed for ${silentS} s reads as silent; one that never has reads as never pushed.`}
      </p>
    </div>
  )
}
