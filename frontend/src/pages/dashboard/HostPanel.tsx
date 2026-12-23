/* Host figures: dials from the page's one poller, then, closed, the last minutes as lines and the facts an operator
   quotes in a bug report. A host the sampler cannot read is a status line, not a row of zeroes. */
import { useState, type ReactNode } from 'react'
import { Link } from 'react-router'
import type { Schemas } from '../../api/client'
import type { SystemInfoState } from '../../hooks/useSystemInfo'
import type { HostStatsState } from '../../hooks/useHostStats'
import { Badge } from '../../components/ui/Badge'
import { Disclosure } from '../../components/ui/Disclosure'
import { KeyValue } from '../../components/ui/KeyValue'
import { Panel } from '../../components/ui/Panel'
import { Sparkline } from '../../components/ui/Sparkline'
import { certLevel, soonest } from './cert'
import { plural } from './fleet'
import { bytes } from './format'
import { ForwardsPanel } from './ForwardsPanel'
import type { Query } from './query'
import { Ring } from './Ring'

const CERT_TONE = { ok: 'ok', warn: 'warn', bad: 'fail' } as const
const diskTone = (percent: number) => (percent >= 90 ? 'fail' : percent >= 80 ? 'warn' : undefined)

export function HostPanel({ stats, info, updates, certs }: {
  stats: HostStatsState
  info: SystemInfoState
  updates: Query<Schemas['UpdateOut'][]>
  certs: Query<Schemas['CertOut'][]>
}) {
  const [about, setAbout] = useState(false)
  const data = stats.data
  const h = data?.host
  const { history } = stats
  const lines: [string, number[]][] = h?.available
    ? [['CPU', history.cpu], ['Memory', history.memory], ...h.disks.map((d): [string, number[]] => [`Disk ${d.name}`, history.disks[d.name] ?? []])]
    : []
  return (
    <Panel title="Host" loading={!data && !stats.error}
      actions={(
        <span className="dash-host-side">
          {data?.age_seconds != null && <span className="muted">{`${Math.round(data.age_seconds)} s ago`}</span>}
          <Link to="/system/stats">Open stats</Link>
        </span>
      )}>
      {stats.error && <p role="alert">{stats.error}</p>}
      {h && !h.available && (
        <p role="status" data-tone="warn">
          Host figures are not available: this manager is not running on Linux, or /proc cannot be read.
        </p>
      )}
      {h?.available && (
        <ul className="dash-rings" aria-label="Host figures">
          <Ring label="CPU use" title="CPU" value={h.cpu_percent}>
            {h.cpu_count != null && <span>{plural(h.cpu_count, 'core')}</span>}
          </Ring>
          {h.memory && (
            <Ring label="Memory use" title="Memory" value={h.memory.percent}>
              <span>{`${bytes(h.memory.used)} of ${bytes(h.memory.total)}`}</span>
            </Ring>
          )}
          {h.disks.map((d) => (
            <Ring key={d.name} label={`Disk ${d.name}`} title={`Disk ${d.name}`} value={d.percent} tone={diskTone(d.percent)}>
              <span>{`${bytes(d.used)} of ${bytes(d.total)}`}</span>
              <code>{d.path}</code>
            </Ring>
          ))}
        </ul>
      )}
      {/* `toggle` does not bubble, so the wrapper listens on the way down. */}
      <div onToggleCapture={() => setAbout(true)}>
        <Disclosure title="About this host" summary="Version, network, the last minutes and every port forward">
          {lines.some(([, points]) => points.length > 1) && (
            <ul className="dash-trends" aria-label="The last five minutes">
              {lines.map(([name, points]) => <li key={name}><span>{name}</span><Sparkline data={points} /></li>)}
            </ul>
          )}
          <KeyValue label="System facts" items={facts(info, updates, certs)} />
          {about && <ForwardsPanel all />}
        </Disclosure>
      </div>
    </Panel>
  )
}

function facts(info: SystemInfoState, updates: Query<Schemas['UpdateOut'][]>, certs: Query<Schemas['CertOut'][]>):
{ term: string; value: ReactNode }[] {
  const i = info.data
  const bridge = i?.listeners.bridge
  const cert = soonest(certs.data)
  const checked = new Set((updates.data ?? []).map((r) => r.app)).size
  return [
    { term: 'Version', value: i?.version ?? info.error ?? '—' },
    ...(i ? [
      { term: 'State directory', value: i.state_dir },
      { term: 'Network', value: i.network.exists ? i.network.name : `${i.network.name} (missing)` },
      { term: 'Listeners', value: `${i.listeners.loopback}${bridge ? `, ${bridge}${i.listeners.bridge_up ? '' : ' (down)'}` : ''}` },
      { term: 'Jobs', value: <Link to="/jobs">{`${i.jobs_running} running, ${i.jobs_interrupted} interrupted`}</Link> },
    ] : []),
    { term: 'Update check', value: updates.data ? `${plural(checked, 'app')} checked` : updates.error ? 'check unavailable' : '—' },
    {
      term: 'Certificate',
      value: cert ? <>{cert.name} <Badge tone={CERT_TONE[certLevel(cert)]} dot>{cert.status}</Badge></> : certs.data ? 'none issued yet' : '—',
    },
  ]
}
