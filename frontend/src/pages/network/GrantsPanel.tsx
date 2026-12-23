import { Link } from 'react-router'
import type { Schemas } from '../../api/client'
import { EmptyState } from '../../components/ui/EmptyState'
import { Panel } from '../../components/ui/Panel'
import { Table, type Column } from '../../components/ui/Table'
import { when } from '../dashboard/format'
import { AppLinks } from './AppLinks'
import { appPath, minutesLeft } from './model'

type Grant = Schemas['GrantOut']

const COLUMNS: Column<Grant>[] = [
  { key: 'tool', label: 'Tool', render: (g) => g.tool },
  { key: 'app', label: 'App', render: (g) => <Link to={appPath(g.app)}>{g.app}</Link> },
  { key: 'network', label: 'Network', render: (g) => g.network },
  {
    key: 'expires_at', label: 'Expires',
    render: (g) => <>{`expires ${when(g.expires_at)}`} <span className="muted">{`(${minutesLeft(g.seconds_left)})`}</span></>,
  },
  { key: 'reachable_apps', label: 'Reachable apps', render: (g) => <AppLinks ids={g.reachable_apps} /> },
]

/** The timed grants as they stand. Read-only: creating and revoking stay on Networks & ports. */
export function GrantsPanel({ grants }: { grants: Grant[] }) {
  return (
    <Panel title="Timed access grants" description="Which tool may reach which app for now, and until when.">
      {grants.length === 0
        ? <EmptyState title="No active grants.">A grant lets a tool reach an app&apos;s network for a set time.</EmptyState>
        : <Table label="Timed access grants" columns={COLUMNS} rows={grants} rowKey={(g) => String(g.id)} />}
      <p className="netmap-foot"><Link to="/settings/network">Create or revoke grants on Networks &amp; ports</Link></p>
    </Panel>
  )
}
