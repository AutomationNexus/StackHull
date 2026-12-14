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
import { ago, when } from './dashboard/format'

type Row = Schemas['FleetRow']

/** One legible chip per status: blindness never reads as healthy. `stale` keeps its counters, but marked. */
const CHIP: Record<Row['status'], { tone?: Tone; text: string }> = {
  ok: { tone: 'ok', text: 'reachable' },
  stale: { tone: 'warn', text: 'stale' },
  never: { tone: 'fail', text: 'never seen' },
  error: { tone: 'fail', text: 'error' },
  'no-token': { tone: 'warn', text: 'no token' },
  disabled: { text: 'disabled' },
}

const isStale = (row: Row) => row.status === 'stale' || row.stale

/** A counter from the last good reading on a stale row: still shown, but never as if it were current. */
function Count({ value, stale }: { value: number | null | undefined; stale: boolean }) {
  if (value == null) return <>—</>
  return stale
    ? <span className="fleet-stale" title="From the last good reading, not the failed recheck">{value}</span>
    : <>{value}</>
}

function Status({ row }: { row: Row }) {
  const chip = CHIP[row.status]
  if (row.status === 'stale') {
    return (
      <div className="fleet-status">
        <span title="The recheck failed; the counters are the last good reading, at most three scrape intervals old">
          <Badge tone={chip.tone} dot>{`${chip.text} — checked ${ago(row.checked_at) || when(row.checked_at)}`}</Badge>
        </span>
        {row.error && <span className="fleet-note" title={row.error}>{row.error}</span>}
      </div>
    )
  }
  return (
    <div className="fleet-status">
      <Badge tone={chip.tone} dot={chip.tone !== undefined}>{chip.text}</Badge>
      {(row.status === 'error' || row.status === 'never' || row.status === 'no-token') && row.error && (
        <span className="fleet-note" title={row.error}>{row.error}</span>
      )}
      {row.status === 'no-token' && <span className="fleet-note">No token stored for this site on the hub.</span>}
    </div>
  )
}

const columns: Column<Row>[] = [
  {
    key: 'site',
    label: 'Site',
    render: (r) => (
      <>
        <strong>{r.name}</strong>
        <span className="fleet-target">{r.target}</span>
        {r.status === 'ok' && r.reported_site_id != null && r.reported_site_id !== r.site && (
          <span title={`The target reported the site id ${r.reported_site_id}`}>
            <Badge tone="warn" dot>{`reports ${r.reported_site_id}`}</Badge>
          </span>
        )}
      </>
    ),
  },
  { key: 'status', label: 'Status', render: (r) => <Status row={r} /> },
  { key: 'version', label: 'Version', render: (r) => r.version ?? '—' },
  { key: 'apps_total', label: 'Apps', num: true, render: (r) => <Count value={r.apps_total} stale={isStale(r)} /> },
  {
    key: 'apps_unhealthy',
    label: 'Unhealthy',
    num: true,
    render: (r) => (r.apps_unhealthy != null && r.apps_unhealthy > 0
      ? <Badge tone={isStale(r) ? 'warn' : 'fail'} dot>{r.apps_unhealthy}</Badge>
      : <Count value={r.apps_unhealthy} stale={isStale(r)} />),
  },
  {
    key: 'updates_available',
    label: 'Updates',
    num: true,
    render: (r) => <Count value={r.updates_available} stale={isStale(r)} />,
  },
  {
    key: 'checked_at',
    label: 'Checked',
    render: (r) => (
      <time dateTime={r.checked_at} title={when(r.checked_at)}>{ago(r.checked_at) || when(r.checked_at)}</time>
    ),
  },
]

/**
 * Overview → Fleet: one read-only row per independent site this hub polls. A site the hub cannot
 * read is never shown as healthy: the chip says why, and a stale row keeps its last good counters
 * visibly marked. A site that is not a hub gets guidance, not an error toast.
 */
export function Fleet() {
  const fleet = useApi<Row[]>('/api/federation/fleet')
  const refresh = <Button icon={<RefreshCw size={14} />} busy={fleet.fetching} onClick={fleet.reload}>Refresh</Button>

  // 409: this site is not a hub. The API refuses the view; the operator must change the role.
  if (fleet.status === 409) {
    return (
      <div className="stack fleet-page">
        <PageHeader title="Fleet" summary="A read-only view of the independent sites this hub polls." actions={refresh} />
        <Panel title="Fleet">
          <EmptyState title="This site is not a federation hub"
            action={<Link className="btn btn-primary" to="/settings/federation">Open Federation settings</Link>}>
            Set the role to hub in Settings → Federation, then add the sites it should read.
          </EmptyState>
        </Panel>
      </div>
    )
  }

  return (
    <div className="stack fleet-page">
      <PageHeader title="Fleet" summary="A read-only view of the independent sites this hub polls." actions={refresh} />
      {fleet.error && <Alert tone="fail">{fleet.error}</Alert>}
      <Panel title="Sites" loading={!fleet.data && !fleet.error}>
        {fleet.data && fleet.data.length > 0 && (
          <Table columns={columns} rows={fleet.data} rowKey={(r) => r.site} label="Fleet sites" />
        )}
        {fleet.data?.length === 0 && (
          <EmptyState title="No sites yet"
            action={<Link className="btn btn-primary" to="/settings/federation">Add a site in Federation settings</Link>}>
            Add the sites this hub should read in Settings → Federation.
          </EmptyState>
        )}
      </Panel>
      <p className="muted">
        Counters come from each site&rsquo;s own metrics. A site the hub has not read recently keeps its last
        good counters, marked stale; a site it has never read shows none.
      </p>
    </div>
  )
}
