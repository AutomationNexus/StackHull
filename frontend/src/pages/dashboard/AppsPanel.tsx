/* The installed apps: large tiles, a table, or one row per stack (the choice remembered in `localStorage`), with
   per-app figures summed from the page's single stats poll and the lifecycle verbs the app page already uses. Every
   verb is a job; the toast names the job it queued. */
import { useId, useState } from 'react'
import { Link } from 'react-router'
import { post, type Schemas } from '../../api/client'
import { useAction } from '../../api/useAction'
import { useStopConfirm } from '../../components/useStopConfirm'
import { AppIcon } from '../../components/AppIcon'
import { Button } from '../../components/ui/Button'
import { Badge, StatusDot } from '../../components/ui/Badge'
import { Skeleton } from '../../components/ui/Skeleton'
import { Table, type Column } from '../../components/ui/Table'
import { Toast, Toasts } from '../../components/ui/Toast'
import type { HostStatsState } from '../../hooks/useHostStats'
import { bytes, pct, useByApp, type AppUse } from './format'
import { tileLink, type Tile } from './appLink'
import { AppTile, type TileActions } from './AppTile'
import { canStart, tileStatus } from './fleet'
import type { Query } from './query'
import { StackView } from './StackView'
import { STATE_TONE } from './stateTone'
import { readView, writeView, type AppView } from './view'

/** Three full rows on a wide screen; a larger fleet starts with these, the apps with a problem always among them. */
export const TILES = 18
const firstTiles = (rows: Tile[]): Tile[] => {
  const bad = (a: Tile) => (tileStatus(a).tone === 'ok' ? 1 : 0)
  const picked = new Set([...rows].sort((a, b) => bad(a) - bad(b)).slice(0, TILES))
  return rows.filter((a) => picked.has(a))
}
const memory = (u: AppUse | undefined) => (u ? bytes(u.memory) : '—')
const cpu = (u: AppUse | undefined) => pct(u?.cpu)

export function AppsPanel({ apps, stats }: { apps: Query<Schemas['AppList']>; stats: HostStatsState }) {
  const id = useId()
  const [view, setView] = useState<AppView>(readView)
  const [all, setAll] = useState(false)
  const [note, setNote] = useState<string | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)
  const { error: startError, run } = useAction()
  const rows = (apps.data?.apps ?? []) as Tile[]
  const use = useByApp(stats.data?.containers)

  const choose = (v: AppView) => {
    setView(v)
    writeView(v)
  }
  const start = (app: Tile) => {
    setActionError(null) // a stale Stop failure must not sit beside a later Start
    void run(async () => {
      const r = await post<Schemas['JobAccepted']>(`/api/apps/${app.id}/start`)
      setNote(`Start of ${app.name} queued (job ${r.job_id}).`)
      apps.reload()
    })
  }
  const queued = (app: Tile, verb: string, jobId: number) => {
    setNote(`${verb[0].toUpperCase()}${verb.slice(1)} of ${app.name} queued (job ${jobId}).`)
    apps.reload()
  }
  const actionFailed = actionError ?? startError

  const act: TileActions = { onStart: start, onQueued: queued, onError: setActionError }
  const loading = !apps.data && !apps.error
  const tiles = all ? rows : firstTiles(rows)

  return (
    <section className="dash-apps" aria-labelledby={id} aria-busy={loading || undefined}>
      <div className="dash-head">
        <h2 id={id}>Your apps</h2>
        <span className="seg" role="group" aria-label="Apps view">
          <button type="button" aria-pressed={view === 'grid'} onClick={() => choose('grid')}>Grid</button>
          <button type="button" aria-pressed={view === 'table'} onClick={() => choose('table')}>Table</button>
          <button type="button" aria-pressed={view === 'stack'} onClick={() => choose('stack')}>By stack</button>
        </span>
        <Link to="/apps">Manage apps</Link>
      </div>
      {loading && <div className="panel dash-plain"><Skeleton lines={3} /></div>}
      {apps.error && <p role="alert">{apps.error}</p>}
      {apps.data && rows.length === 0 && (
        <div className="panel dash-plain dash-none"><p>Nothing installed yet. <Link to="/store">Open the store</Link>.</p></div>
      )}
      {rows.length > 0 && view === 'stack' && <div className="panel dash-plain"><StackView /></div>}
      {rows.length > 0 && view === 'grid' && (
        <ul className="dash-tiles" aria-label="Installed apps">
          {tiles.map((a) => <AppTile key={a.id} app={a} use={use[a.id]} {...act} />)}
        </ul>
      )}
      {rows.length > TILES && view === 'grid' && (
        <Button size="sm" className="dash-all" aria-expanded={all} onClick={() => setAll(!all)}>
          {all ? 'Show fewer apps' : `Show all ${rows.length} apps`}
        </Button>
      )}
      {rows.length > 0 && view === 'table' && (
        <div className="panel dash-plain"><Table columns={columns(use, act)} rows={rows} rowKey={(a) => a.id} caption="Installed apps" /></div>
      )}
      {actionFailed && <p role="alert">{actionFailed}</p>}
      <Toasts>{note && <Toast tone="ok" onDismiss={() => setNote(null)}>{note}</Toast>}</Toasts>
    </section>
  )
}

export function State({ app }: { app: Tile }) {
  // The dot never carries the meaning alone: the state word sits beside it. `absent` on an installed app reads
  // as "missing" (the same word the counters use), since it should be there but no container exists.
  // A pending update that only a manual apply takes (a floating tag's digest move) never reads as an auto update.
  const label = app.state === 'absent' ? 'missing' : app.state
  return (
    <span className="app-state">
      <StatusDot tone={STATE_TONE[app.state] ?? 'info'} />{label}
      {app.update_available && app.update_manual_only && <Badge>manual only</Badge>}
    </span>
  )
}

function Actions({ app, onStart, onQueued, onError }: { app: Tile } & TileActions) {
  const link = tileLink(app)
  const stop = useStopConfirm({
    appId: app.id, name: app.name,
    onStarted: (jobId, verb) => onQueued(app, verb, jobId),
    onError,
  })
  return (
    <div className="actions row">
      {link && <a href={link} target="_blank" rel="noreferrer">{`Open ${app.name}`}</a>}
      <Button size="sm" aria-label={`Restart ${app.name}`} disabled={stop.busy} onClick={() => void stop.act('restart')}>Restart</Button>
      {canStart(app)
        ? <Button size="sm" aria-label={`Start ${app.name}`} onClick={() => onStart(app)}>Start</Button>
        : <Button size="sm" aria-label={`Stop ${app.name}`} disabled={stop.busy} onClick={() => void stop.act('stop')}>Stop</Button>}
      {stop.dialog}
    </div>
  )
}

function columns(use: Record<string, AppUse>, act: TileActions): Column<Tile>[] {
  return [
    {
      key: 'name',
      label: 'App',
      render: (a) => (
        <span className="app-cell"><AppIcon id={a.id} name={a.name} hasIcon={a.has_icon} />
          <Link to={`/apps/${a.id}`}>{a.name}</Link></span>
      ),
    },
    { key: 'state', label: 'State', render: (a) => <State app={a} /> },
    { key: 'cpu', label: 'CPU', num: true, render: (a) => cpu(use[a.id]) },
    { key: 'memory', label: 'Memory', num: true, render: (a) => memory(use[a.id]) },
    { key: 'actions', label: 'Actions', render: (a) => <Actions app={a} {...act} /> },
  ]
}
