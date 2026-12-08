import { Link } from 'react-router'
import { Badge } from '../../components/ui/Badge'
import { Panel } from '../../components/ui/Panel'
import { Wildcard } from './AppLinks'
import { when } from '../dashboard/format'
import { appPath, groupByHome, portLine, portSummary, viaLabel, type MapApp, type MapMembership, type MapNetwork } from './model'

/** "<network> via <label>"; a join made on the running container says "live" in words (the tooltip only repeats it). */
function Join({ m }: { m: MapMembership }) {
  return (
    <li>
      {`${m.network} via ${viaLabel(m, (iso) => when(iso))}`}
      {m.live && <> <span className="netmap-live" title="joined while running; re-applied after a recreate">live</span></>}
    </li>
  )
}

function AppRow({ app }: { app: MapApp }) {
  const also = app.memberships.filter((m) => m.via !== 'home')
  return (
    <li className="netmap-app">
      <p className="netmap-app-head">
        <Link to={appPath(app.id)}>{app.id}</Link>
        {app.stack ? <span className="muted">{app.stack}</span> : null}
        {app.vpn ? <Badge tone="info">shared VPN</Badge> : null}
        {app.wildcard_published ? <Wildcard /> : null}
      </p>
      {also.length > 0 && (
        <div className="netmap-also">
          <span className="muted">Also on</span>
          <ul className="netmap-inline" aria-label={`${app.id} also on`}>{also.map((m, i) => <Join key={`${m.network}-${m.via}-${i}`} m={m} />)}</ul>
        </div>
      )}
      {app.ports.length === 0
        ? <p className="muted">{portSummary(app.ports)}</p>
        : (
          <details className="netmap-ports">
            <summary>{portSummary(app.ports)}</summary>
            <ul className="netmap-portlist">
              {app.ports.map((p, i) => (
                <li key={`${p.container}-${p.host_ip}-${p.host_port}-${p.proto}-${i}`}>
                  {portLine(p)}
                  {p.p2p ? <> <span className="netmap-tag">p2p</span></> : null}
                  {p.wildcard ? <> <Wildcard /></> : null}
                </li>
              ))}
            </ul>
          </details>
        )}
    </li>
  )
}

/** The installed apps under the network each lives on: a grouped list, not a wide table, so it holds at 390 px. */
export function AppsByNetwork({ networks, apps }: { networks: MapNetwork[]; apps: MapApp[] }) {
  const groups = groupByHome(networks, apps)
  return (
    <Panel title="Apps">
      {groups.length === 0 && <p className="muted">No apps are installed.</p>}
      {groups.map((g) => (
        <section key={g.network} className="netmap-group">
          <h3>{g.network}</h3>
          <ul className="netmap-apps">{g.apps.map((a) => <AppRow key={a.id} app={a} />)}</ul>
        </section>
      ))}
    </Panel>
  )
}
