/* RecentEvents: the newest five `GET /api/activity` rows, which is this product's event feed (there is no
   `/api/events` route). It asks once, when it is mounted: the popover around it mounts it on opening. */
import { useEffect, useState } from 'react'
import { Link } from 'react-router'
import { api, type Schemas } from '../../api/client'
import { ago } from '../../pages/dashboard/format'

/** How many rows are shown, and how many the API is asked for. */
const RECENT = 5

export function RecentEvents({ onNavigate }: { onNavigate: () => void }) {
  const [events, setEvents] = useState<Schemas['ActivityItem'][] | null>(null)
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    let live = true
    api<Schemas['ActivityList']>(`/api/activity?limit=${RECENT}`).then(
      (d) => { if (live) setEvents(d.items.slice(0, RECENT)) },
      () => { if (live) setFailed(true) },
    )
    return () => { live = false }
  }, [])

  return (
    <>
      {failed ? (
        <p className="muted">Events are unavailable right now.</p>
      ) : events === null ? (
        <p className="muted">Loading events…</p>
      ) : events.length === 0 ? (
        <p className="muted">No events yet.</p>
      ) : (
        <ul className="events">
          {events.map((e) => (
            <li key={e.id}>
              <span className="event-action" title={e.action}>{e.action}</span>
              {e.target && <span className="event-target muted" title={e.target}>{e.target}</span>}
              <time dateTime={e.ts} className="muted">{ago(e.ts)}</time>
            </li>
          ))}
        </ul>
      )}
      <Link to="/audit" className="popover-all" onClick={onNavigate}>Audit log</Link>
    </>
  )
}
