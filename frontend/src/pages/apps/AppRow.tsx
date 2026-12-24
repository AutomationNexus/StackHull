/* One installed app on one line: select, favourite, name, state and badges, the quick link and a menu with the rest.
   Stop and Restart go through the same check for dependent apps as everywhere else (useStopConfirm). */
import { Link } from 'react-router'
import { describeError, post, type Schemas } from '../../api/client'
import { AppIcon } from '../../components/AppIcon'
import { useStopConfirm } from '../../components/useStopConfirm'
import { Badge } from '../../components/ui/Badge'
import { EllipsisVertical, ExternalLink, Star } from '../../components/ui/icons'
import { tileLink, type Tile } from '../dashboard/appLink'
import { State } from '../dashboard/AppsPanel'
import { ActionMenu, type MenuItem } from './ActionMenu'

export function AppRow({ app, automatic, favourite, selected, onFavourite, onSelect, onRemove, onJob, onError }: {
  app: Tile
  /** Safe updates install by themselves. */
  automatic: boolean
  favourite: boolean
  selected: boolean
  onFavourite: () => void
  onSelect: (on: boolean) => void
  onRemove: () => void
  onJob: (jobId: number) => void
  onError: (message: string | null) => void
}) {
  const stop = useStopConfirm({ appId: app.id, name: app.name, onStarted: (id) => onJob(id), onError })
  const link = tileLink(app)
  async function start() {
    onError(null)
    try {
      onJob((await post<Schemas['JobAccepted']>(`/api/apps/${app.id}/start`)).job_id)
    } catch (e) {
      onError(describeError(e))
    }
  }
  const down = app.state === 'stopped' || app.state === 'absent'
  const items: MenuItem[] = [
    { label: 'Restart', name: `Restart ${app.name}`, onSelect: () => void stop.act('restart') },
    down ? { label: 'Start', name: `Start ${app.name}`, onSelect: () => void start() }
      : { label: 'Stop', name: `Stop ${app.name}`, onSelect: () => void stop.act('stop') },
    ...(app.group === 'builtin' ? [] : [{ label: 'Remove…', name: `Remove… ${app.name}`, danger: true, onSelect: onRemove }]),
  ]
  return (
    <li className="app-row" data-selected={selected || undefined}>
      <input type="checkbox" aria-label={`Select ${app.name}`} checked={selected} onChange={(e) => onSelect(e.target.checked)} />
      <button type="button" className="app-star" aria-label={`Favourite ${app.name}`} aria-pressed={favourite} onClick={onFavourite}><Star /></button>
      <AppIcon id={app.id} name={app.name} hasIcon={app.has_icon} />
      <Link className="app-row-name" to={`/apps/${app.id}`} aria-label={`${app.name} details`}>{app.name}</Link>
      <span className="app-row-facts">
        <State app={app} />
        {/* the apps list already says whether any container has a pending version or digest offer */}
        {app.update_available && <Badge tone="info">Update available</Badge>}
        {automatic && <Badge>Auto-update</Badge>}
        {app.publish_legacy && (
          // text, never colour alone: the name says which app and what is open; the detail link is the way in
          <span className="badge" data-tone="warn" role="note" aria-label={`Legacy ports open: ${app.name}`}>Legacy ports</span>
        )}
      </span>
      <span className="app-row-actions">
        {link && <a className="btn btn-sm" href={link} target="_blank" rel="noreferrer" aria-label={`Open ${app.name}`}><ExternalLink /><span className="app-open-word">Open</span></a>}
        <ActionMenu size="sm" label={`Actions for ${app.name}`} items={items}><EllipsisVertical /></ActionMenu>
      </span>
      {stop.dialog}
    </li>
  )
}
