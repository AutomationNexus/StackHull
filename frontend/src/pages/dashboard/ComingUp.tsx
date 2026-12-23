/* What the server does next by itself, as a short timeline: running jobs, the next backup, the update window and the
   certificate check, then how the last backup went. Times are the operator's own, the exact UTC stamp is the tooltip.
   Every other scheduled task is on the Jobs page. */
import { Link } from 'react-router'
import type { Schemas } from '../../api/client'
import { Badge, type Tone } from '../../components/ui/Badge'
import { Panel } from '../../components/ui/Panel'
import type { SystemInfoState } from '../../hooks/useSystemInfo'
import { moment, newestBackup, plural, upcoming } from './fleet'
import { ago, bytes, when } from './format'
import type { Query } from './query'

const SET_TONE: Record<string, Tone> = { ok: 'ok', failed: 'fail' }

export function ComingUp({ schedules, backups, info, autoUpdates }: {
  schedules: Query<Schemas['ScheduleOut'][]>
  backups: Query<Schemas['BackupOut'][]>
  info: SystemInfoState
  /** How many apps the update window may update; with none it changes nothing and is not listed. */
  autoUpdates: number
}) {
  const next = upcoming(schedules.data ?? [], autoUpdates)
  const jobs = info.data?.jobs_running ?? 0
  const last = newestBackup(backups.data)
  const scheduled = next.some((n) => n.name === 'backups.run')
  return (
    <Panel title="Coming up" actions={<Link to="/jobs">All scheduled tasks</Link>}
      loading={(!schedules.data && !schedules.error) || (!backups.data && !backups.error)}>
      {schedules.error && <p role="alert">{schedules.error}</p>}
      {(jobs > 0 || next.length > 0) && (
        <ul className="dash-line" aria-label="Coming up">
          {jobs > 0 && <li><span className="dash-line-when">Now</span><Link to="/jobs">{`${plural(jobs, 'job')} running`}</Link></li>}
          {next.map((n) => (
            <li key={n.name}>
              <time className="dash-line-when" dateTime={n.at} title={when(n.at)}>{moment(n.at)}</time>
              <Link to={n.to}>{n.title}</Link>
            </li>
          ))}
        </ul>
      )}
      {schedules.data && !scheduled && <p>Backups are not scheduled.</p>}
      {backups.error && <p role="alert">{backups.error}</p>}
      {backups.data && !last && <p>No backup set yet.</p>}
      {last && (
        <p className="dash-last" title={`Backup set ${last.id}`}>
          <span>Last backup{' '}
            {last.finished_at
              ? <time dateTime={last.finished_at} title={when(last.finished_at)}>{ago(last.finished_at)}</time>
              : 'not finished'}
            {`, ${bytes(last.size)}${last.apps ? `, ${plural(last.apps.length, 'app')}` : ''}`}
          </span>
          <Badge tone={SET_TONE[last.status] ?? 'warn'} dot>{last.status}</Badge>
          {last.encrypted ? <Badge>encrypted</Badge> : <Badge tone="warn" dot>unencrypted</Badge>}
          <Link to="/settings/backups">Open Backups</Link>
        </p>
      )}
    </Panel>
  )
}
