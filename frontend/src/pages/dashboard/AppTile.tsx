/* One app as a large tile. The whole tile is one link: to the app's own address while it is up, else to its page here.
   Everything else is behind a small menu, a plain disclosure: Escape, a click elsewhere or tabbing out closes it. */
import { useEffect, useId, useRef, useState } from 'react'
import { Link } from 'react-router'
import { AppIcon } from '../../components/AppIcon'
import { Badge, StatusDot } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { useStopConfirm } from '../../components/useStopConfirm'
import { tileLink, type Tile } from './appLink'
import { tileStatus } from './fleet'
import { bytes, pct, type AppUse } from './format'

export interface TileActions {
  onStart: (a: Tile) => void
  onQueued: (a: Tile, verb: string, jobId: number) => void
  onError: (message: string | null) => void
}

export const canStart = (a: Tile) => a.state === 'stopped' || a.state === 'absent'

const Dots = () => (
  <svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor" aria-hidden="true" focusable="false">
    <circle cx="12" cy="5" r="1.8" /><circle cx="12" cy="12" r="1.8" /><circle cx="12" cy="19" r="1.8" />
  </svg>
)

export function AppTile({ app, use, onStart, onQueued, onError }: { app: Tile; use?: AppUse } & TileActions) {
  const [open, setOpen] = useState(false)
  const id = useId()
  const corner = useRef<HTMLDivElement>(null)
  const toggle = useRef<HTMLButtonElement>(null)
  const link = tileLink(app)
  const direct = canStart(app) ? null : link // the address of an app that is down only answers with an error
  const status = tileStatus(app)
  const page = `/apps/${app.id}`
  const stop = useStopConfirm({
    appId: app.id, name: app.name,
    onStarted: (jobId, verb) => onQueued(app, verb, jobId),
    onError,
  })

  useEffect(() => {
    if (!open) return
    const outside = (e: PointerEvent) => {
      if (!corner.current?.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener('pointerdown', outside)
    return () => document.removeEventListener('pointerdown', outside)
  }, [open])

  // The menu goes before the action runs, so the focus (and a dialog's way back) is the button that stays.
  const pick = (act: () => void) => () => {
    setOpen(false)
    toggle.current?.focus()
    act()
  }

  return (
    <li className="dash-tile" data-state={app.state} data-open={open || undefined}>
      {direct
        ? <a className="dash-cover" href={direct} target="_blank" rel="noreferrer" aria-label={`Open ${app.name}`}><AppIcon id={app.id} name={app.name} hasIcon={app.has_icon} /><span>{app.name}</span></a>
        : <Link className="dash-cover" to={page}><AppIcon id={app.id} name={app.name} hasIcon={app.has_icon} /><span>{app.name}</span></Link>}
      <p className="dash-tile-state"><StatusDot tone={status.tone} />{use && !canStart(app) ? `${status.text}, ${bytes(use.memory)}` : status.text}</p>
      {app.update_available && <Badge tone={app.update_manual_only ? undefined : 'accent'}>{app.update_manual_only ? 'Update, manual only' : 'Update'}</Badge>}
      <div className="dash-corner" ref={corner}
        onKeyDown={(e) => {
          if (e.key !== 'Escape' || !open) return
          setOpen(false)
          toggle.current?.focus()
        }}
        onBlur={(e) => {
          // No next element means a click on something that takes no focus; the pointer listener judges that one.
          if (e.relatedTarget && !e.currentTarget.contains(e.relatedTarget)) setOpen(false)
        }}>
        <button type="button" ref={toggle} className="btn-ghost dash-more" aria-label={`More for ${app.name}`}
          aria-expanded={open} aria-controls={open ? id : undefined} aria-busy={stop.busy || undefined} onClick={() => setOpen(!open)}>
          <Dots />
        </button>
        {open && (
          <div className="dash-menu" id={id} role="group" aria-label={`Actions for ${app.name}`}>
            <p>{`CPU ${pct(use?.cpu)} · Memory ${use ? bytes(use.memory) : '—'}`}</p>
            <Link to={page} aria-label={`Details of ${app.name}`}>Details</Link>
            {link && !direct && <a href={link} target="_blank" rel="noreferrer" aria-label={`Open ${app.name}`}>Open</a>}
            <Button size="sm" variant="ghost" aria-label={`Restart ${app.name}`} disabled={stop.busy} onClick={pick(() => void stop.act('restart'))}>Restart</Button>
            {canStart(app)
              ? <Button size="sm" variant="ghost" aria-label={`Start ${app.name}`} onClick={pick(() => onStart(app))}>Start</Button>
              : <Button size="sm" variant="ghost" aria-label={`Stop ${app.name}`} disabled={stop.busy} onClick={pick(() => void stop.act('stop'))}>Stop</Button>}
          </div>
        )}
      </div>
      {stop.dialog}
    </li>
  )
}
