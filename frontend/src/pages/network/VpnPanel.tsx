import { Link } from 'react-router'
import { EmptyState } from '../../components/ui/EmptyState'
import { KeyValue } from '../../components/ui/KeyValue'
import { Panel } from '../../components/ui/Panel'
import { AppLinks } from './AppLinks'
import { flagText, type MapVpn } from './model'

/** The shared VPN as configured: whether it is deployed, who is meant to use it, and the networks its namespace is on. */
export function VpnPanel({ vpn }: { vpn: MapVpn }) {
  if (!vpn.deployed && vpn.members.length === 0) {
    return (
      <Panel title="Shared VPN">
        <EmptyState title="No VPN in use" action={<Link to="/settings/vpn">Shared VPN settings</Link>}>
          The shared VPN is not deployed and no app uses it.
        </EmptyState>
      </Panel>
    )
  }
  return (
    <Panel title="Shared VPN">
      <KeyValue items={[
        { term: 'Deployed', value: vpn.deployed ? 'yes' : 'no' },
        { term: 'Members', value: <AppLinks ids={vpn.members} /> },
        { term: 'Deployed members', value: <AppLinks ids={vpn.deployed_members} /> },
        { term: 'Networks', value: vpn.networks.length > 0 ? vpn.networks.join(', ') : <span className="muted">none</span> },
        { term: 'Port forwarding', value: flagText(vpn.port_forwarding) },
      ]} />
      <p className="netmap-foot"><Link to="/settings/vpn">Shared VPN settings</Link></p>
    </Panel>
  )
}
