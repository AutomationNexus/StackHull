/* The counter row (WP-56): one StatTile per question an operator asks on arrival. Each tile's label is
   its link to the page that answers it. Counts come from the app records, never from Docker's
   reachability: an `/api/apps` failure reads as unavailable, never as "0 apps". */
import { Link } from 'react-router'
import type { Schemas } from '../../api/client'
import { Badge } from '../../components/ui/Badge'
import { StatTile } from '../../components/ui/StatTile'
import type { SystemInfoState } from '../../hooks/useSystemInfo'
import { certLevel, soonest } from './cert'
import type { Query } from './query'

const TONE = { ok: 'ok', warn: 'warn', bad: 'fail' } as const

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`

export function Counters({ apps, updates, certs, info }: {
  apps: Query<Schemas['AppList']>
  updates: Query<Schemas['UpdateOut'][]>
  certs: Query<Schemas['CertOut'][]>
  info: SystemInfoState
}) {
  const list = apps.data?.apps ?? []
  const running = list.filter((a) => a.state === 'running').length
  const stopped = list.filter((a) => a.state === 'stopped').length
  // `partial` is the API's word for "some containers are up" (lifecycle/status.py): the app needs a look.
  const unhealthy = list.filter((a) => a.state === 'partial').length

  // The server's own pending definition (updates/apply.py): a newer digest that was not rolled back.
  const pending = (updates.data ?? []).filter(
    (u) => u.available_digest !== null && u.available_digest !== u.held_digest,
  ).length
  const checked = updates.data?.length ?? 0

  const cert = soonest(certs.data)
  const expires = cert
    ? cert.days_left === null ? 'No expiry known' : `${plural(cert.days_left, 'day')} left`
    : certs.error ? '—' : 'No certificate'

  return (
    <ul className="stat-grid counters">
      <StatTile as="li" label={<Link to="/apps">Apps</Link>}
        value={apps.error ? '—' : `${running} running`}
        meta={apps.error ? 'state unavailable' : `${stopped} stopped · ${unhealthy} unhealthy`} />
      <StatTile as="li" label={<Link to="/settings/updates">Updates</Link>}
        value={updates.error ? '—' : `${pending} available`}
        meta={updates.error ? 'check unavailable' : `${plural(checked, 'image')} checked`} />
      <StatTile as="li" label={<Link to="/settings/domain">Certificate</Link>}
        value={expires}
        meta={cert ? cert.name : certs.error ? certs.error : 'none issued yet'}>
        {cert && <Badge tone={TONE[certLevel(cert)]} dot>{cert.status}</Badge>}
      </StatTile>
      <StatTile as="li" label={<Link to="/jobs">Jobs</Link>}
        value={info.data ? `${info.data.jobs_running} running` : '—'}
        meta={info.data ? `${info.data.jobs_interrupted} interrupted` : info.error ?? 'waiting for figures'} />
    </ul>
  )
}
