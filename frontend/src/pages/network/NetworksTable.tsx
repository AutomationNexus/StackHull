import { Link } from 'react-router'
import { EmptyState } from '../../components/ui/EmptyState'
import { Panel } from '../../components/ui/Panel'
import { Table, type Column } from '../../components/ui/Table'
import { AppLinks, Wildcard } from './AppLinks'
import { kindLabel, type MapHost, type MapNetwork } from './model'

const COLUMNS: Column<MapNetwork>[] = [
  {
    key: 'name', label: 'Network',
    render: (n) => <><strong>{n.name}</strong> <span className="muted">{kindLabel(n.kind)}</span></>,
  },
  {
    key: 'subnets', label: 'Subnets',
    render: (n) => (
      <>
        <span className="netmap-line">{`IPv4 ${n.v4_subnet ?? 'not recorded'}`}</span>
        <span className="netmap-line">{`IPv6 ${n.v6_subnet ?? 'not recorded'}`}</span>
      </>
    ),
  },
  { key: 'home_apps', label: 'At home', render: (n) => <AppLinks ids={n.home_apps} /> },
  { key: 'visitors', label: 'Visitors', render: (n) => <AppLinks ids={n.visitors} /> },
]

/** Where the apps publish: the operator's publish addresses, or every interface when none is set. A family with
    no address is the wildcard bind, so it carries the same warning as a wildcard port. */
function HostLine({ host }: { host: MapHost }) {
  const v4: string | null = host.publish_ip_v4
  const v6: string | null = host.publish_ip_v6
  if (!v4 && !v6) {
    return <p className="netmap-host">Published on every interface (no publish address set) <Wildcard /></p>
  }
  return (
    <p className="netmap-host">
      {`Published on ${v4 ? `IPv4 ${v4}` : 'IPv4 on every interface'}, ${v6 ? `IPv6 ${v6}` : 'IPv6 on every interface'}`}
      {!v4 || !v6 ? <> <Wildcard /></> : null}
    </p>
  )
}

/** Every network the server lists, who is at home on it and who visits it. Sorted as the server sends it. */
export function NetworksTable({ networks, host }: { networks: MapNetwork[]; host: MapHost }) {
  return (
    <Panel title="Networks" description="Each network with the apps that live on it and the apps that only visit.">
      {networks.length === 0
        ? <EmptyState title="No networks are set up yet.">Finish the <Link to="/">Setup checklist</Link> on the dashboard first.</EmptyState>
        : <Table label="Networks and their apps" columns={COLUMNS} rows={networks} rowKey={(n) => n.name} />}
      <HostLine host={host} />
    </Panel>
  )
}
