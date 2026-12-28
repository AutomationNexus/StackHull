/* Health → Library report: where the local files in Radarr and Sonarr and the streamed copies in Mycelium differ.
   The page only shows the last report and starts a new one. A side that was not known is said to be so: its groups
   read "Not known", never 0. */
import { useState } from 'react'
import { post, type Schemas } from '../../api/client'
import { useAction } from '../../api/useAction'
import { useApi } from '../../api/useApi'
import { JobView } from '../../components/JobView'
import { Alert } from '../../components/ui/Alert'
import { Badge } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { EmptyState } from '../../components/ui/EmptyState'
import { Field, Select } from '../../components/ui/Field'
import { PageHeader } from '../../components/ui/PageHeader'
import { Panel } from '../../components/ui/Panel'
import { RelativeTime } from '../../components/ui/RelativeTime'
import { Table, type Column } from '../../components/ui/Table'
import { Segmented } from '../../components/ui/Toolbar'

type Report = Schemas['LibraryReport']
type Side = Schemas['ReportSide']
type Count = Schemas['ReportGroup']
type Item = Schemas['ReportItem']
type Kind = Count['kind']
type Group = Count['group']

const URL = '/api/system/library-report'
const PAGE = 50
const KINDS = [['films', 'Films'], ['series', 'Series']] as const

/** What a group is, and which episodes its "of" counts for a season. */
const GROUPS: readonly { id: Group; label: string; of: string }[] = [
  { id: 'local_only', label: 'Local file, no streamed copy', of: 'local episodes' },
  { id: 'stream_only', label: 'Streamed copy, not found in Radarr or Sonarr', of: 'streamed episodes' },
  { id: 'neither', label: 'In Radarr or Sonarr, no file and no streamed copy', of: 'episodes that are out' },
  { id: 'failed', label: 'Streamed copy that did not play the last time', of: 'streamed episodes' },
  { id: 'unopened', label: 'Streamed copy, never opened as far as Mycelium knows', of: 'streamed episodes' },
]

const STATES: Record<Side['state'], readonly ['ok' | 'warn' | 'info', string]> = {
  ok: ['ok', 'Complete'],
  partial: ['warn', 'Incomplete'],
  stopped: ['warn', 'Stopped'],
  missing: ['info', 'Not installed'],
  unknown: ['warn', 'Not known'],
}

const SIDES: Column<Side>[] = [
  { key: 'name', label: 'App' },
  { key: 'state', label: 'State', render: (s) => <Badge tone={STATES[s.state][0]} dot>{STATES[s.state][1]}</Badge> },
  { key: 'titles', label: 'Titles', num: true, render: (s) => s.titles ?? 'Not known' },
  { key: 'unmatched', label: 'Could not be matched', num: true },
  { key: 'why', label: 'Reason', render: (s) => s.why ?? '' },
]

const ITEMS: Record<Kind, Column<Item>[]> = {
  films: [{ key: 'title', label: 'Title' }, { key: 'year', label: 'Year', num: true }],
  series: [
    { key: 'title', label: 'Title' },
    { key: 'year', label: 'Year', num: true },
    { key: 'season', label: 'Season', num: true, render: (i) => (i.season === 0 ? 'Specials' : i.season) },
    { key: 'episodes', label: 'Episodes', num: true, render: (i) => `${String(i.episodes)} of ${String(i.of)}` },
  ],
}

const plural = (n: number, one: string, more = `${one}s`) => `${String(n)} ${n === 1 ? one : more}`

const upcoming = (n: number | null) => (n === null ? 'not known' : String(n))

function countText(c: Count | undefined): string {
  if (c?.titles == null) return 'Not known'
  return c.kind === 'films' || c.titles === 0 ? String(c.titles) : `${String(c.titles)} (${plural(c.episodes ?? 0, 'episode')})`
}

/** One page of a group, with the way to the next one. */
function GroupRows({ kind, group, kept, label }: { kind: Kind; group: Group; kept: number; label: string }) {
  const [offset, setOffset] = useState(0)
  const { data, error, loading } = useApi<Schemas['ReportPage']>(`${URL}/items?kind=${kind}&group=${group}&offset=${String(offset)}&limit=${String(PAGE)}`)
  const total = data?.total ?? 0
  return (
    <>
      {error && <Alert tone="fail">{error}</Alert>}
      {loading && <p role="status">Loading the list…</p>}
      {data && <Table label={label} columns={ITEMS[kind]} rows={data.items} rowKey={(_, i) => String(offset + i)} />}
      {data && total < kept && <p className="muted">{`Only the first ${String(total)} of ${String(kept)} rows are kept in the report.`}</p>}
      {(offset > 0 || total > PAGE) && (
        <div className="actions">
          <span className="muted" aria-live="polite">
            {data ? `${String(Math.min(offset + 1, total))} to ${String(Math.min(offset + PAGE, total))} of ${String(total)}` : ''}
          </span>
          <Button disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>Previous</Button>
          <Button disabled={!data || offset + PAGE >= total} onClick={() => setOffset(offset + PAGE)}>Next</Button>
        </div>
      )}
    </>
  )
}

function Differences({ report }: { report: Report }) {
  const [kind, setKind] = useState<Kind>('films')
  const [group, setGroup] = useState<Group>('local_only')
  const find = (k: Kind, g: Group) => report.groups?.find((c) => c.kind === k && c.group === g)
  const now = GROUPS.find((g) => g.id === group)!
  const count = find(kind, group)
  const columns: Column<(typeof GROUPS)[number]>[] = [
    { key: 'label', label: 'Difference' },
    ...KINDS.map(([k, label]) => ({ key: k, label, num: true, render: (g: (typeof GROUPS)[number]) => countText(find(k, g.id)) })),
  ]
  return (
    <>
      <Panel title="Differences" description="Not known: an app that this count needs was away or gave no complete answer, so nothing was compared.">
        <Table label="Counts" columns={columns} rows={[...GROUPS]} rowKey={(g) => g.id} />
        {(report.not_on_share ?? 0) > 0 && (
          <p className="muted">{`${plural(report.not_on_share ?? 0, 'title or episode', 'titles or episodes')} in Mycelium's list but not on its share: counted here only.`}</p>
        )}
        {report.upcoming && (report.upcoming.films !== 0 || report.upcoming.series !== 0) && (
          <p className="muted">
            {`Without a file and not out yet, or without a date: films ${upcoming(report.upcoming.films)}, episodes ${upcoming(report.upcoming.series)}. Counted here only.`}
          </p>
        )}
      </Panel>
      <Panel title="Titles" actions={<Segmented label="Kind" value={kind} options={KINDS} onChange={setKind} />}
        description={kind === 'series' ? `One row for each season. The second number of Episodes counts the ${now.of} of that season.` : undefined}>
        <Field id="library-group" label="Show">
          <Select value={group} onChange={(e) => setGroup(e.target.value as Group)} options={GROUPS.map((g) => ({ value: g.id, label: g.label }))} />
        </Field>
        {count?.rows == null ? (
          <EmptyState title="Not known">An app that this list needs was away or gave no complete answer. Make a new report when it runs.</EmptyState>
        ) : count.rows === 0 ? (
          <EmptyState title="None">No title is in this group.</EmptyState>
        ) : (
          <GroupRows key={`${report.at ?? ''} ${kind} ${group}`} kind={kind} group={group} kept={count.rows} label={now.label} />
        )}
      </Panel>
    </>
  )
}

/** The last library report, and the button that makes a new one. Nothing here changes a title. */
export function LibraryReport() {
  const { data, error, loading, reload } = useApi<Report>(URL)
  const action = useAction()
  const [jobId, setJobId] = useState<number | null>(null)
  const [running, setRunning] = useState(false)
  const start = () =>
    action.run(async () => {
      setRunning(true)
      try {
        setJobId((await post<Schemas['JobAccepted']>(URL, {})).job_id)
      } catch (e) {
        setRunning(false)
        throw e
      }
    })
  const unmatched = data?.sides?.reduce((n, s) => n + s.unmatched, 0) ?? 0
  return (
    <div className="stack system-ops">
      <PageHeader
        title="Library report"
        summary={
          'Where the local files in Radarr and Sonarr and the streamed copies in Mycelium differ. It only looks: nothing is ' +
          'added, searched, tagged or deleted.'
        }
        actions={<Button disabled={running} onClick={() => void start()}>Make a new report</Button>}
      />
      {(action.error ?? error) && <Alert tone="fail">{action.error ?? error}</Alert>}
      {data?.problem && <Alert tone="warn">{data.problem}</Alert>}
      {jobId !== null && <JobView key={jobId} jobId={jobId} onEnd={() => { setRunning(false); reload() }} />}
      {loading && <p role="status">Loading the last report…</p>}
      {data && !data.at && !data.problem && jobId === null && (
        <EmptyState title="No report yet">Press Make a new report. Sonarr is asked about each series one by one, so a large library takes longer.</EmptyState>
      )}
      {data?.at && (
        <>
          <Panel title="Both sides" actions={<span className="muted">Made <RelativeTime at={data.at} /></span>}
            description="Titles are matched by IMDb id, never by name. What changed after the report was made is not in it.">
            <Table label="Both sides" columns={SIDES} rows={data.sides ?? []} rowKey={(s) => s.app} />
            {unmatched > 0 && (
              <p className="muted">
                A title that could not be matched has no usable IMDb id, or episodes whose number is missing or unclear; a series counts once. What could not be matched is in no list below, but the same title on the other side can be.
              </p>
            )}
          </Panel>
          <Differences report={data} />
        </>
      )}
    </div>
  )
}
