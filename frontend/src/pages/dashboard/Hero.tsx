/* The first block of the dashboard: one sentence that says how the server is, the four figures an operator asks for on
   arrival, two actions, and the ship. The sentence never claims more than the answers say: until both the attention
   answer and the app list are in it is "checking", and a failed first check says so and offers Retry. */
import { useId, useState } from 'react'
import { Link } from 'react-router'
import { post, type Schemas } from '../../api/client'
import { useAction } from '../../api/useAction'
import { Button } from '../../components/ui/Button'
import { StatusDot, type Tone } from '../../components/ui/Badge'
import { Database, Plus } from '../../components/ui/icons'
import { RelativeTime } from '../../components/ui/RelativeTime'
import { countsAsAvailable } from '../../components/updates/versions'
import type { AttentionState } from '../../hooks/useAttention'
import type { Tile } from './appLink'
import { certLevel, soonest } from './cert'
import { backupProblem, fleetOf, fleetSentence, newestBackup, plural, uptime, verdict, type HeroState } from './fleet'
import { NEEDS_CARDS } from './NeedsYou'
import type { Query } from './query'
import { Sea, Ship } from './Ship'

const NONE = '—'
/** Said under a figure whose own refresh failed: what is shown is the last answer. */
const STALE = 'Last known, could not refresh'
const stale = (q: Query<unknown>) => q.data !== undefined && !!q.error
const CERT_TONE: Record<string, Tone> = { warn: 'warn', bad: 'fail' }

/** "Failed first load" means no answer was ever received: an empty answer followed by a failed refresh is still quiet. */
const heroState = (a: AttentionState): HeroState =>
  a.loading ? 'loading' : a.urgent.length > 0 ? 'urgent' : a.error && a.generatedAt === null ? 'error' : 'quiet'

function certWords(certs: Query<Schemas['CertOut'][]>): { value: string; title?: string; tone?: Tone } {
  const cert = soonest(certs.data)
  if (!cert) return { value: certs.data ? 'None yet' : certs.error ? NONE : '…' }
  return {
    value: cert.status === 'failed' ? 'Failed' : cert.days_left === null ? 'No expiry known' : `${plural(cert.days_left, 'day')} left`,
    title: `${cert.name}: ${cert.status}`, tone: CERT_TONE[certLevel(cert)],
  }
}

export function Hero({ attention, apps, updates, certs, backups, hostName, uptimeSeconds }: {
  attention: AttentionState
  apps: Query<Schemas['AppList']>
  updates: Query<Schemas['UpdateOut'][]>
  certs: Query<Schemas['CertOut'][]>
  backups: Query<Schemas['BackupOut'][]>
  hostName: string | null
  uptimeSeconds: number | null | undefined
}) {
  const id = useId()
  const [job, setJob] = useState<number | null>(null)
  const { error, pending, run } = useAction()
  const state = heroState(attention)
  const list = apps.data?.apps as Tile[] | undefined
  const fleet = list && fleetOf(list)
  const says = verdict({ state, urgent: attention.urgent.length, fleet, appsFailed: !!apps.error })
  const busy = state === 'loading' || (state === 'quiet' && !fleet && !apps.error)
  const { info } = attention.counts
  const cert = certWords(certs)
  const last = newestBackup(backups.data)
  const problem = last && backupProblem(last)
  const when = last && <RelativeTime at={last.finished_at ?? last.started_at} />
  // An update counts once per app, and only when the attention item would count it too.
  const pendingUpdates = updates.data && new Set(updates.data.filter(countsAsAvailable).map((r) => r.app)).size
  const up = uptime(uptimeSeconds)

  const backUp = () => void run(async () => {
    setJob(null)
    setJob((await post<Schemas['JobAccepted']>('/api/backups/run', {})).job_id)
  })

  return (
    <section className="dash-hero on-deck" aria-label="Server status" aria-describedby={id} aria-busy={busy || undefined} data-state={state}>
      <Sea />
      <div className="dash-say">
        <p className="dash-host">
          <span className="dash-pill"><StatusDot tone={says.tone} />{says.pill}</span>
          <span className="dash-host-name">{[hostName, up].filter(Boolean).join(', ')}</span>
        </p>
        <h2 id={id}>{says.title}</h2>
        {state === 'error'
          ? (
            <div className="dash-lead">
              <p className="dash-said" role="alert">{attention.error}</p>
              <Button size="sm" onClick={attention.reload} busy={attention.refreshing}>Retry</Button>
            </div>
          )
          : (
            <p className="dash-lead">
              {fleet ? `${stale(apps) ? 'Last known: ' : ''}${fleetSentence(fleet)}` : apps.error ? 'The app list could not be read.' : 'Reading your apps.'}
              {attention.urgent.length > NEEDS_CARDS
                ? <> <Link to="/attention">{`Show all (${attention.items.length})`}</Link></>
                : info > 0 && <> <Link to="/attention">{plural(info, 'note')}</Link></>}
            </p>
          )}
        <dl className="dash-facts">
          <div>
            <dt><Link to="/apps">Apps running</Link></dt>
            <dd>{fleet ? `${fleet.running} of ${fleet.total}` : apps.error ? NONE : '…'}</dd>
            {stale(apps) && <dd className="dash-fact-note">{STALE}</dd>}
          </div>
          <div>
            <dt><Link to="/settings/backups">Last backup</Link></dt>
            <dd>
              {problem ? <><StatusDot tone={problem.tone} />{problem.text}</> : when ?? (backups.data ? 'None yet' : backups.error ? NONE : '…')}
            </dd>
            {problem && <dd className="dash-fact-note">{when}</dd>}
            {stale(backups) && <dd className="dash-fact-note">{STALE}</dd>}
          </div>
          <div>
            <dt><Link to="/settings/certificates">Certificate</Link></dt>
            <dd title={cert.title}>{cert.tone && <StatusDot tone={cert.tone} />}{cert.value}</dd>
            {stale(certs) && <dd className="dash-fact-note">{STALE}</dd>}
          </div>
          <div>
            <dt><Link to="/settings/updates">Updates</Link></dt>
            <dd>{pendingUpdates !== undefined ? `${pendingUpdates} available` : updates.error ? NONE : '…'}</dd>
            {stale(updates) && <dd className="dash-fact-note">{STALE}</dd>}
          </div>
        </dl>
        <div className="dash-acts">
          <Link className="btn btn-primary" to="/store"><Plus />Add an app</Link>
          <Button icon={<Database />} busy={pending} onClick={backUp}>Back up now</Button>
        </div>
        {error && <p className="dash-said" role="alert">{error}</p>}
        {job !== null && <p className="dash-said" role="status">Backup queued. <Link to={`/jobs/${job}`}>{`Follow job ${job}`}</Link></p>}
      </div>
      <Ship apps={list ?? []} name={hostName} />
    </section>
  )
}
