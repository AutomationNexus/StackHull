/* Recent activity in plain words. The page asks for it without the scheduler's own rows, `feedOf` folds the records of
   one event into one line, and the newest backup set stands in for the scheduled backups that are left out. The audit
   log keeps every raw row; a line's tooltip names the exact UTC time, the action and who did it. */
import { Link } from 'react-router'
import type { Schemas } from '../../api/client'
import { StatusDot } from '../../components/ui/Badge'
import { Panel } from '../../components/ui/Panel'
import { newestBackup } from './fleet'
import { ago, bytes, when } from './format'
import type { Query } from './query'
import { backupEvent, feedOf } from './words'

const LINES = 6

export function ActivityPanel({ activity, backups, names }: {
  activity: Query<Schemas['ActivityList']>
  backups?: Schemas['BackupOut'][]
  names: ReadonlyMap<string, string>
}) {
  const backup = backupEvent(newestBackup(backups?.filter((b) => b.finished_at)), bytes)
  const rows = activity.data ? feedOf(activity.data.items, names, backup).slice(0, LINES) : []
  return (
    <Panel title="Recent activity" actions={<Link to="/audit">Open audit log</Link>}
      loading={!activity.data && !activity.error}>
      {activity.error && <p role="alert">{activity.error}</p>}
      {activity.data && rows.length === 0 && <p>No activity yet</p>}
      {rows.length > 0 && (
        <ul className="dash-feed" aria-label="Recent activity">
          {rows.map((e) => (
            <li key={e.id} title={`${when(e.ts)}, ${e.source}`}>
              <StatusDot tone={e.tone} />
              <span>{e.text}</span>
              <time dateTime={e.ts}>{ago(e.ts)}</time>
            </li>
          ))}
        </ul>
      )}
    </Panel>
  )
}
