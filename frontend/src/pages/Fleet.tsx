import { useCallback } from 'react'
import { Link } from 'react-router'
import type { Schemas } from '../api/client'
import { useApi } from '../api/useApi'
import { useReloadEvery } from '../hooks/useReloadEvery'
import { HealthBadge } from '../components/observe/HealthBadge'
import { Alert } from '../components/ui/Alert'
import { Badge } from '../components/ui/Badge'
import { Button } from '../components/ui/Button'
import { EmptyState } from '../components/ui/EmptyState'
import { PageHeader } from '../components/ui/PageHeader'
import { Panel } from '../components/ui/Panel'
import { Table, type Column } from '../components/ui/Table'
import { RefreshCw } from '../components/ui/icons'
import {
  DASH, DEFAULT_SILENT_S, FLEET_POLL_MS, STATUS_CHIP, factText, healthChip, shownStatus, type AgentRow,
} from '../lib/observe'
import { ago, when } from './dashboard/format'

function Status({ row, known, receiverReady }: {
  row: AgentRow
  /** False when the list could not be refreshed: the last answer is shown, but its status is unknown. */
  known: boolean
  receiverReady: boolean
}) {
  // The server settles the status (disabled, no live token, never pushed, then the age of the last push), so a
  // disabled or token-less site never reads as pushing, however recent its last push; this only names it.
  const status = shownStatus(row, known)
  const chip = STATUS_CHIP[status]
  return (
    <div className="fleet-status">
      <Badge tone={chip.tone} dot>{chip.text}</Badge>
      {status === 'disabled' && <span className="fleet-note">Disabled: listed, never alerted on.</span>}
      {status === 'pending' && <span className="fleet-note">Alerting on it turns on at its first push.</span>}
      {status === 'no-token' && (
        <span className="fleet-note">
          {receiverReady ? 'Mint a push token for this site in Settings → Observe.' : 'Push tokens are not available yet.'}
        </span>
      )}
      {row.last_error && (
        <span className="fleet-note" title={row.last_error}>{`Last rejection: ${row.last_error}`}</span>
      )}
    </div>
  )
}

function Health({ row, known }: { row: AgentRow; known: boolean }) {
  const chip = healthChip(row, known)
  return <HealthBadge chip={chip} dot />
}

/** A fact cell: the value, or a dash for a fact the hub does not have (read back from Prometheus, so it can be missing). */
function Fact({ value, known }: { value: string | number | null | undefined; known: boolean }) {
  const text = known ? factText(value) : DASH
  if (text !== DASH) return <>{text}</>
  return <span title="Not available"><span aria-hidden="true">{DASH}</span><span className="sr-only">not available</span></span>
}

function columns(known: boolean, receiverReady: boolean): Column<AgentRow>[] {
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
    { key: 'status', label: 'Status', render: (r) => <Status row={r} known={known} receiverReady={receiverReady} /> },
    { key: 'healthy', label: 'Health', render: (r) => <Health row={r} known={known} /> },
    {
      key: 'last_push_at',
      label: 'Last push',
      render: (r) => (r.last_push_at
        ? <time dateTime={r.last_push_at} title={when(r.last_push_at)}>{ago(r.last_push_at) || when(r.last_push_at)}</time>
        : 'never'),
    },
    { key: 'version', label: 'Version', render: (r) => <Fact value={r.facts?.version} known={known} /> },
    { key: 'apps_total', label: 'Apps', num: true, render: (r) => <Fact value={r.facts?.apps_total} known={known} /> },
    { key: 'apps_unhealthy', label: 'Unhealthy', num: true, render: (r) => <Fact value={r.facts?.apps_unhealthy} known={known} /> },
    { key: 'updates_available', label: 'Updates', num: true, render: (r) => <Fact value={r.facts?.updates_available} known={known} /> },
    { key: 'live_count', label: 'Live tokens', num: true, render: (r) => r.live_count },
  ]
}

/**
 * Overview → Fleet: one read-only row per site that pushes to this hub. Everything on it is the server's word: the
 * status and health come from the hub's own receipt times, and the version, app, unhealthy-app and update counts
 * from the site's own exported metrics (a dash when the hub has none). A site that has never pushed, is disabled,
 * holds no live token, or has gone silent is never shown healthy. The list and the settings it leans on (the
 * silence limit, the receiver) are read again every `FLEET_POLL_MS` and when the window regains focus; when a read
 * fails, the last list stays on screen but every status reads unknown, never the last one. Managing the sites and
 * their tokens is Settings → Observe.
 */
export function Fleet() {
  const agents = useApi<AgentRow[]>('/api/observe/agents', { focusRefresh: true })
  const settings = useApi<Schemas['ObserveSettingsResponse']>('/api/settings/observe', { focusRefresh: true })
  const push = useApi<Schemas['PushStatus']>('/api/observe/push', { focusRefresh: true })
  const { reload: reloadAgents } = agents
  const { reload: reloadSettings } = settings
  const { reload: reloadPush } = push
  const reloadAll = useCallback(() => { reloadAgents(); reloadSettings(); reloadPush() }, [reloadAgents, reloadSettings, reloadPush])
  useReloadEvery(reloadAll, agents.fetching, FLEET_POLL_MS)
  const silentS = settings.data?.values.agent_silent_s ?? DEFAULT_SILENT_S
  const known = !agents.error
  // Token guidance waits for the hub to say its receiver is there; an unanswered question is "not yet".
  const receiverReady = push.data?.receiver_ready === true
  const refresh = <Button icon={<RefreshCw size={14} />} busy={agents.fetching} onClick={reloadAll}>Refresh</Button>
  const sites = agents.data?.filter((r) => r.agent.kind === 'site')
  const summary = 'A read-only view of the sites that push their metrics to this hub.'

  return (
    <div className="stack fleet-page">
      <PageHeader title="Fleet" summary={summary} actions={refresh} />
      {agents.error && (
        <Alert tone="fail">
          {`${agents.error}${sites ? ' The list below is the last one received; every status is unknown until a refresh succeeds.' : ''}`}
        </Alert>
      )}
      <Panel title="Sites" loading={!agents.data && !agents.error}>
        {sites && sites.length > 0 && (
          <Table columns={columns(known, receiverReady)} rows={sites} rowKey={(r) => r.agent.id} label="Fleet sites" />
        )}
        {sites?.length === 0 && (
          <EmptyState title="No sites yet"
            action={<Link className="btn btn-primary" to="/settings/observe">Add a site in Observe settings</Link>}>
            {receiverReady
              ? 'On a hub, add each site as an agent of kind Site in Settings → Observe, then mint its push token.'
              : 'On a hub, add each site as an agent of kind Site in Settings → Observe. Push tokens become available when the push receiver ships.'}
          </EmptyState>
        )}
      </Panel>
      <p className="muted">
        {`Status is measured by this hub when a push arrives, so a site's own clock never counts. A site that has not pushed for ${silentS} s reads as silent; one that never has reads as never pushed. Version and app counts come from the site's own metrics and show a dash when the hub has none. The list refreshes every ${FLEET_POLL_MS / 1000} s.`}
      </p>
    </div>
  )
}
