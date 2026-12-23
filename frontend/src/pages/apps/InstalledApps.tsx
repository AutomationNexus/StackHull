/* The installed-apps page: the top-level "Apps" nav entry. One compact list with the state, an open update and
   automatic updates per app; a search, a state filter, a sort and favourites that this browser remembers. Selecting
   apps offers one action for all of them (BulkActions). "By stack" keeps a section per stack, in stack order, with
   its roll-up and "Add apps…"; built-in and custom apps follow in "Other". A group the stack list does not know (or
   a failed `/api/stacks` read) is titled by its id, so the page never blanks. The store is reached by "Add app". */
import { useState, type ReactNode } from 'react'
import { Link } from 'react-router'
import { describeError, post, type Schemas } from '../../api/client'
import { useApi } from '../../api/useApi'
import { JobView } from '../../components/JobView'
import { RemoveDialog } from '../../components/RemoveDialog'
import { StackInstallDialog } from '../../components/StackInstallDialog'
import { StackPlanBanner } from '../../components/StackPlanBanner'
import { StackRollup } from '../../components/StackRollup'
import { Button } from '../../components/ui/Button'
import { Select } from '../../components/ui/Field'
import { FilterBar } from '../../components/ui/FilterBar'
import { PageHeader } from '../../components/ui/PageHeader'
import { Panel } from '../../components/ui/Panel'
import { Segmented } from '../../components/ui/Toolbar'
import { useStackPlan } from '../../components/useStackPlan'
import type { Tile } from '../dashboard/appLink'
import { inStackOrder, stackTitle } from '../store/groups'
import { AppRow } from './AppRow'
import { BulkActions } from './BulkActions'
import { JobLines } from './JobLines'
import { readFavourites, readLayout, writeFavourites, writeLayout, type Layout } from './listPrefs'
import { SwitchBanner } from './SwitchBanner'
import { PENDING } from './switchRules'
import { CHECKING, useJobLines, waiting, type JobLine } from './useJobLines'

const isOther = (a: Tile) => a.group === 'builtin' || a.group === 'custom'
/** The page's reads refresh when the operator comes back to it. */
const REFRESH_ON_FOCUS = { focusRefresh: true } as const

type Show = 'all' | 'running' | 'not-running' | 'updates'
const SHOWS: Record<Show, (a: Tile) => boolean> = {
  all: () => true,
  running: (a) => a.state === 'running',
  'not-running': (a) => a.state !== 'running',
  updates: (a) => a.update_available === true,
}
type Sort = 'favourites' | 'name' | 'state'
const SORTS = [
  { value: 'favourites', label: 'Favourites first' }, { value: 'name', label: 'Name' }, { value: 'state', label: 'Not running first' },
]
const LAYOUTS = [['list', 'List'], ['stack', 'By stack']] as const

function sorted(apps: Tile[], sort: Sort, favourites: readonly string[]): Tile[] {
  const first = (a: Tile) => Number(sort === 'favourites' ? !favourites.includes(a.id) : sort === 'state' ? a.state === 'running' : 0)
  return [...apps].sort((a, b) => first(a) - first(b) || a.name.localeCompare(b.name))
}

export function InstalledApps() {
  const apps = useApi<Schemas['AppList']>('/api/apps?installed=true', REFRESH_ON_FOCUS)
  const switches = useApi<Schemas['SwitchList']>('/api/switches', REFRESH_ON_FOCUS)
  const stacks = useApi<Schemas['StackList']>('/api/stacks', REFRESH_ON_FOCUS)
  // only for the "Auto-update" badge: when this read fails the badge is left out, the list stays
  const updates = useApi<Schemas['UpdateOut'][]>('/api/updates', REFRESH_ON_FOCUS)
  const plan = useStackPlan()
  const [filter, setFilter] = useState('')
  const [show, setShow] = useState<Show>('all')
  const [sort, setSort] = useState<Sort>('favourites')
  const [layout, setLayout] = useState<Layout>(readLayout)
  const [favourites, setFavourites] = useState<string[]>(readFavourites)
  const [picked, setPicked] = useState<readonly string[]>([])
  // The newest job is shown with its log; the ones started before it keep a line each until they are cleared.
  const [job, setJob] = useState<{ id: number; name: string } | null>(null)
  const [earlier, setEarlier] = useState<JobLine[]>([])
  const [adding, setAdding] = useState<string | null>(null)
  const [removal, setRemoval] = useState<{ preview: Schemas['RemovePreview']; name: string } | null>(null)
  const [error, setError] = useState<string | null>(null)
  const reloadAll = () => { apps.reload(); switches.reload(); stacks.reload(); updates.reload() }
  useJobLines(earlier, (next) => setEarlier((l) => l.map((x) => ({ ...x, ...next.get(x.id) }))), reloadAll)
  const follow = (id: number, name: string) => {
    setEarlier((l) => [
      ...l.filter((x) => x.jobId !== id),
      ...(job && job.id !== id ? [{ id: String(job.id), name: job.name, jobId: job.id, status: CHECKING, misses: 0 }] : []),
    ])
    setJob({ id, name })
  }
  const open = (switches.data?.switches ?? []).filter((s) => PENDING.includes(s.state))

  const stackList = stacks.data?.stacks
  const all = (apps.data?.apps ?? []) as Tile[]
  const needle = filter.trim().toLowerCase()
  const found = needle ? all.filter((a) => a.name.toLowerCase().includes(needle) || a.id.toLowerCase().includes(needle)) : all
  const rows = sorted(found.filter(SHOWS[show]), sort, favourites)
  const byStack = new Map<string, Tile[]>()
  for (const a of rows.filter((x) => !isOther(x))) byStack.set(a.group, [...(byStack.get(a.group) ?? []), a])
  const other = rows.filter(isOther)
  const adder = adding ? stackList?.find((s) => s.id === adding) : undefined
  const automatic = new Set((updates.data ?? []).filter((r) => r.auto_update_effective).map((r) => r.app))
  const selected = all.filter((a) => picked.includes(a.id)) // an app that is gone is no longer selected
  const allShown = rows.length > 0 && rows.every((a) => picked.includes(a.id))

  const star = (id: string) => {
    const next = favourites.includes(id) ? favourites.filter((x) => x !== id) : [...favourites, id]
    setFavourites(next)
    writeFavourites(next)
  }
  const pick = (ids: string[], on: boolean) => setPicked((p) => (on ? [...new Set([...p, ...ids])] : p.filter((x) => !ids.includes(x))))

  async function askRemove(a: Tile) {
    setError(null)
    try {
      setRemoval({ preview: await post<Schemas['RemovePreview']>(`/api/apps/${a.id}/remove/preview`), name: a.name })
    } catch (e) {
      setError(describeError(e))
    }
  }

  const list = (items: Tile[]) => (
    <ul className="app-rows">
      {items.map((a) => (
        <AppRow key={a.id} app={a} automatic={automatic.has(a.id)} favourite={favourites.includes(a.id)} selected={picked.includes(a.id)}
          onFavourite={() => star(a.id)} onSelect={(on) => pick([a.id], on)} onRemove={() => void askRemove(a)}
          onJob={(id) => follow(id, a.name)} onError={setError} />
      ))}
    </ul>
  )
  const label = ([v, text]: [Show, string]) => [v, `${text} ${found.filter(SHOWS[v]).length}`] as const

  return (
    <div className="stack installed-apps">
      <PageHeader title="Installed apps"
        summary={all.length > 0 ? `${all.length} installed. Open one to change it, or select several to act on them together.` : 'The apps installed on this host.'}
        actions={<Link to="/store" className="btn btn-primary">Add app</Link>} />
      {open.map((s) => <SwitchBanner key={s.id} sw={s} link onJob={(id) => follow(id, `Switch to ${s.to_app}`)} />)}
      <StackPlanBanner state={plan} stacks={stackList} onJobEnd={reloadAll} />
      {job && <JobView key={job.id} jobId={job.id} onEnd={reloadAll} />}
      {earlier.length > 0 && (
        <Panel title="Earlier jobs" actions={(
          <Button size="sm" disabled={earlier.every(waiting)} onClick={() => setEarlier((l) => l.filter(waiting))}>Clear ended jobs</Button>
        )}>
          <JobLines label="Earlier jobs" lines={earlier} />
        </Panel>
      )}
      {adder && (
        <StackInstallDialog key={adder.id} stack={adder} onClose={() => setAdding(null)}
          onStarted={() => { setAdding(null); plan.follow() }} onConflict={plan.follow} />
      )}
      {removal && (
        <RemoveDialog preview={removal.preview} name={removal.name} onClose={() => setRemoval(null)}
          onStarted={(id) => { setRemoval(null); follow(id, removal.name) }} />
      )}
      <FilterBar label="Filter apps" search={{ label: 'Filter installed apps', value: filter, onChange: setFilter }}
        count={apps.data ? `${rows.length} of ${all.length} apps` : undefined}
        onClear={filter || show !== 'all' ? () => { setFilter(''); setShow('all') } : undefined}>
        <Segmented label="Show" value={show} onChange={setShow} options={([
          ['all', 'All'], ['running', 'Running'], ['not-running', 'Not running'], ['updates', 'Updates'],
        ] as [Show, string][]).map(label)} />
        <Select aria-label="Sort apps" value={sort} options={SORTS} onChange={(e) => setSort(e.target.value as Sort)} />
        <Segmented label="Layout" value={layout} options={LAYOUTS} onChange={(v) => { setLayout(v); writeLayout(v) }} />
      </FilterBar>
      {error && <p role="alert">{error}</p>}
      {apps.error && rows.length > 0 && <p role="alert">{`This list may be out of date: ${apps.error}`}</p>}
      {(!apps.data || rows.length === 0) && (
        <Panel title="Installed apps" loading={!apps.data && !apps.error}>
          {apps.error && <p role="alert">{apps.error}</p>}
          {apps.data && all.length === 0 && <p>Nothing installed yet. <Link to="/store">Open the store</Link>.</p>}
          {all.length > 0 && rows.length === 0 && (
            <p>{filter ? `No installed app matches "${filter}"${show === 'all' ? '' : ' in this view'}.` : 'No app in this view.'}</p>
          )}
        </Panel>
      )}
      {rows.length > 0 && (
        <label className="select-all">
          <input type="checkbox" checked={allShown} onChange={(e) => pick(rows.map((a) => a.id), e.target.checked)} /> Select all shown
        </label>
      )}
      {layout === 'list' && rows.length > 0 && <Section title="All apps">{list(rows)}</Section>}
      {layout === 'stack' && inStackOrder(byStack, stackList).map(([id, items]) => {
        const info = stackList?.find((s) => s.id === id)
        const title = stackTitle(id, stackList)
        return (
          <Section key={id} title={title}
            action={info?.members.some((m) => !m.installed)
              ? <Button size="sm" aria-label={`Add apps… ${title}`} onClick={() => setAdding(id)}>Add apps…</Button> : null}>
            {info && <StackRollup rollup={info.rollup} />}
            {list(items)}
          </Section>
        )
      })}
      {layout === 'stack' && other.length > 0 && <Section title="Other">{list(other)}</Section>}
      <BulkActions selected={selected} hidden={selected.filter((a) => !rows.includes(a)).length}
        onClear={() => setPicked([])} onEnd={reloadAll} />
    </div>
  )
}

function Section({ title, action, children }: { title: string; action?: ReactNode; children: ReactNode }) {
  return <Panel title={title} actions={action}>{children}</Panel>
}
