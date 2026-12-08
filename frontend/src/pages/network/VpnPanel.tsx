import { Link } from 'react-router'
import { Panel } from '../../components/ui/Panel'
import { AppLinks } from './AppLinks'
import { flagText, type MapVpn } from './model'

/** The shared VPN as configured: whether it is deployed, who is meant to use it, and the networks its namespace is on. */
export function VpnPanel({ vpn }: { vpn: MapVpn }) {
  if (!vpn.deployed && vpn.members.length === 0) {
    return (
      <Panel title="Shared VPN">
        <p className="muted">The shared VPN is not deployed and no app uses it. <Link to="/settings/vpn">Shared VPN settings</Link></p>
      </Panel>
    )
  }
  return (
    <Panel title="Shared VPN">
      <dl className="netmap-facts">
        <dt>Deployed</dt><dd>{vpn.deployed ? 'yes' : 'no'}</dd>
        <dt>Members</dt><dd><AppLinks ids={vpn.members} /></dd>
        <dt>Deployed members</dt><dd><AppLinks ids={vpn.deployed_members} /></dd>
        <dt>Networks</dt><dd>{vpn.networks.length > 0 ? vpn.networks.join(', ') : <span className="muted">none</span>}</dd>
        <dt>Port forwarding</dt><dd>{flagText(vpn.port_forwarding)}</dd>
      </dl>
      <p className="netmap-foot"><Link to="/settings/vpn">Shared VPN settings</Link></p>
    </Panel>
  )
}
