import { Badge, type Tone } from '../ui/Badge'
import { Panel } from '../ui/Panel'
import type { DnsStatus } from './types'

const TONE: Record<string, Tone> = { ok: 'ok', no: 'fail', unknown: 'warn' }

const DNSSEC_TONE: Record<string, Tone> = { active: 'ok', inactive: 'warn', unknown: 'info' }

/** What the desired records are built from: the public IPv4, the host IPv6 and its /64, DNSSEC, the IPv4 proofs. */
export function FactsCard({ status }: { status: DnsStatus }) {
  const { public_v4: v4, host_v6: v6, host_v6_prefix: prefix, dnssec, nat4 } = status.facts
  return (
    <Panel title="Facts">
      <dl className="kv">
        <dt>Public IPv4</dt>
        <dd>
          {v4.value ?? 'unknown'}{' '}
          {v4.value && (v4.fresh ? <Badge tone="ok" dot>fresh</Badge> : <Badge tone="warn" dot>{`stale${v4.at ? `, seen ${v4.at}` : ''}`}</Badge>)}
        </dd>
        <dt>Host IPv6</dt>
        <dd>{v6 ?? 'none'}</dd>
        <dt>IPv6 /64</dt>
        <dd>{prefix ?? 'none'}</dd>
        <dt>DNSSEC</dt>
        <dd><Badge tone={DNSSEC_TONE[dnssec] ?? 'info'} dot>{dnssec}</Badge></dd>
        <dt>IPv4 proof per port</dt>
        <dd>
          {nat4.length === 0 && 'no ports'}
          {nat4.map((p) => (
            <span key={`${p.port}/${p.proto}`}><Badge tone={TONE[p.state] ?? 'info'} dot>{`${p.port}/${p.proto} ${p.state}`}</Badge>{' '}</span>
          ))}
        </dd>
      </dl>
    </Panel>
  )
}
