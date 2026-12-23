import { useState } from 'react'
import { Alert } from '../components/ui/Alert'
import { Badge, StatusDot } from '../components/ui/Badge'
import { Button } from '../components/ui/Button'
import { ChoiceCards } from '../components/ui/ChoiceCards'
import { ConfirmDialog } from '../components/ui/ConfirmDialog'
import { Disclosure } from '../components/ui/Disclosure'
import { EmptyState } from '../components/ui/EmptyState'
import { Field, Input, Select, Toggle } from '../components/ui/Field'
import { FilterBar } from '../components/ui/FilterBar'
import { KeyValue } from '../components/ui/KeyValue'
import { LockedValue } from '../components/ui/LockedValue'
import { LogView } from '../components/ui/LogView'
import { Meter } from '../components/ui/Meter'
import { PageHeader } from '../components/ui/PageHeader'
import { Panel } from '../components/ui/Panel'
import { RelativeTime } from '../components/ui/RelativeTime'
import { SettingsForm } from '../components/ui/SaveBar'
import { SettingRow } from '../components/ui/SettingRow'
import { Skeleton } from '../components/ui/Skeleton'
import { Sparkline } from '../components/ui/Sparkline'
import { StatusHero } from '../components/ui/StatusHero'
import { StatTile } from '../components/ui/StatTile'
import { Table, type Column, type SortDir } from '../components/ui/Table'
import { Tabs } from '../components/ui/Tabs'
import { Toast, Toasts } from '../components/ui/Toast'
import { Segmented, Toolbar } from '../components/ui/Toolbar'
import * as Icons from '../components/ui/icons'
import { Check, Plus, RefreshCw, Search, Trash2, X } from '../components/ui/icons'
import { useSettingsForm } from '../hooks/useSettingsForm'

// Dev-only style guide: the tokens and every primitive, rendered once per
// theme. App.tsx registers it under import.meta.env.DEV through a dynamic import, so production never has it.
const CPU = [12, 18, 15, 22, 19, 27, 24, 31, 22, 18, 25, 21, 17, 20]
const SWATCHES = ['bg-page', 'bg-solid', 'glass-1', 'glass-2', 'accent-text', 'accent-fill', 's1', 's2', 's3', 'n1', 'n2', 'status-ok']
const TONES = ['ok', 'warn', 'fail', 'info', 'accent'] as const
const TABS = [{ id: 'overview', label: 'Overview' }, { id: 'settings', label: 'Settings' }, { id: 'logs', label: 'Logs' }]
const MODES = [{ value: 'routed', label: 'Routed prefix' }, { value: 'off', label: 'Off' }] as const
const FILTERS = [['all', 'All'], ['running', 'Running']] as const

type Row = { app: string; status: string; cpu: number; mem: string }
const ROWS: Row[] = [
  { app: 'sonarr', status: 'running', cpu: 2.1, mem: '312 MB' },
  { app: 'radarr', status: 'running', cpu: 1.4, mem: '288 MB' },
  { app: 'qbittorrent', status: 'stopped', cpu: 0, mem: '0 MB' },
]
const COLUMNS: Column<Row>[] = [
  { key: 'app', label: 'App', sort: true },
  { key: 'status', label: 'Status', render: (r) => <Badge tone={r.status === 'running' ? 'ok' : 'warn'} dot>{r.status}</Badge> },
  { key: 'cpu', label: 'CPU %', num: true, sort: true, render: (r) => r.cpu.toFixed(1) },
  { key: 'mem', label: 'Memory', num: true },
]

const EXPOSURE = [
  { value: 'lan', label: 'Home network only', help: 'Reachable from devices in your home.' },
  { value: 'public', label: 'Internet', help: 'Anyone with the address reaches the sign-in page.' },
] as const

type Demo = { zone: string; timeout: string; exposure: 'lan' | 'public'; auto: boolean; token: string }
const DEFAULTS: Partial<Demo> = { zone: 'UTC', timeout: '120', auto: true }

/** One page of settings with every state of the row and the save bar. The second section refuses a timeout above 600. */
function SettingsDemo({ id }: { id: (name: string) => string }) {
  const [saved, setSaved] = useState<Demo>({ zone: 'Europe/Berlin', timeout: '120', exposure: 'lan', auto: true, token: 'example-token' })
  const form = useSettingsForm<Demo>({
    saved,
    defaults: DEFAULTS,
    validate: (v) => (v.zone.trim() ? {} : { zone: 'Enter a time zone.' }),
    sections: [
      { id: id('basics'), label: 'Basics', keys: ['zone', 'auto'], save: async (v) => setSaved((s) => ({ ...s, zone: v.zone, auto: v.auto })) },
      {
        id: id('access'), label: 'Access', keys: ['timeout', 'exposure', 'token'], consequence: 'Restarts Traefik.',
        save: async (v) => {
          if (Number(v.timeout) > 600) throw new Error('timeout')
          setSaved((s) => ({ ...s, timeout: v.timeout, exposure: v.exposure, token: v.token }))
        },
        fieldErrors: () => ({ timeout: 'At most 600 seconds.' }),
      },
    ],
  })
  const { values: v, set, row } = form
  return (
    <SettingsForm form={form} label="Example settings">
      <Panel title="Setting rows" description="Label and help left, the control right." {...form.section(id('basics'))}>
        <SettingRow label="Time zone" help="Used for schedules and log times." {...row('zone')}>
          <Input value={v.zone} onChange={(e) => set('zone', e.target.value)} />
        </SettingRow>
        <SettingRow label="Automatic updates" help="Installs safe updates in the update window." {...row('auto')}>
          <Toggle checked={v.auto} onChange={(e) => set('auto', e.target.checked)} />
        </SettingRow>
        <SettingRow label="Config folder" help="Can't change while apps are installed." group locked>
          <LockedValue>/srv/hull/config</LockedValue>
        </SettingRow>
      </Panel>
      <Panel title="Access" {...form.section(id('access'))}>
        <SettingRow label="Health timeout" help="Above 600 the save is refused, to show a partial save." {...row('timeout')}>
          <Input inputMode="numeric" unit="seconds" value={v.timeout} onChange={(e) => set('timeout', e.target.value)} />
        </SettingRow>
        <SettingRow label="API token" {...row('token')}>
          <Input reveal="API token" copy="Copy API token" autoComplete="off" value={v.token} onChange={(e) => set('token', e.target.value)} />
        </SettingRow>
        <SettingRow label="Who can open it" wide group {...row('exposure')}>
          <ChoiceCards value={v.exposure} options={EXPOSURE} onChange={(x) => set('exposure', x)} />
        </SettingRow>
        <Disclosure title="Advanced" summary="Port, extra options">
          <SettingRow label="Port" error="Port 80 is taken."><Input defaultValue="80" /></SettingRow>
        </Disclosure>
      </Panel>
    </SettingsForm>
  )
}

function Gallery({ theme }: { theme: 'dark' | 'light' }) {
  const [tab, setTab] = useState('overview')
  const [sort, setSort] = useState<{ key: string; dir: SortDir }>({ key: 'app', dir: 'asc' })
  const [filter, setFilter] = useState<'all' | 'running'>('all')
  const [search, setSearch] = useState('')
  const [show, setShow] = useState(true)
  const [ask, setAsk] = useState(false)
  const rows = [...ROWS].sort((a, b) => {
    const key = sort.key as keyof Row
    return String(a[key]).localeCompare(String(b[key]), undefined, { numeric: true }) * (sort.dir === 'asc' ? 1 : -1)
  })
  const id = (name: string) => `sg-${theme}-${name}`

  return (
    <section data-theme={theme} className="styleguide" aria-label={`${theme} theme`} style={{ padding: 'var(--sp-6)' }}>
      <div className="stack">
        <PageHeader title="Style guide" summary={`Every primitive, ${theme} theme.`}
          actions={<><Button variant="ghost" icon={<RefreshCw />}>Refresh</Button><Button variant="primary" icon={<Plus />}>Install</Button></>} />
        <PageHeader title="Sonarr" back={{ to: '/apps', label: 'Installed apps' }} status={<Badge tone="ok" dot>Running</Badge>}
          meta={<><span>4.0.10</span><span>Started <RelativeTime at="2026-12-01T08:00:00Z" /></span></>}
          actions={<Button variant="danger">Remove</Button>} />
        <StatusHero tone="ok" label="All good" title="Everything runs" lead="11 of 12 apps are up; one is stopped on purpose."
          facts={[{ term: 'Apps', value: '11 / 12' }, { term: 'CPU', value: '21 %' }]}
          actions={<><Button variant="primary">Open the store</Button><Button>See activity</Button></>} />
        <SettingsDemo id={id} />
        <FilterBar label="Filter apps" search={{ label: 'Search apps', value: search, onChange: setSearch }} count="12 apps"
          onClear={search ? () => setSearch('') : undefined}>
          <Segmented label="Show" value={filter} options={FILTERS} onChange={setFilter} />
        </FilterBar>
        <Disclosure title="A card that opens" summary="For settings few people need"><p>Its content.</p></Disclosure>
        <div className="actions row"><Button variant="danger" onClick={() => setAsk(true)}>Ask first</Button></div>
        {ask && (
          <ConfirmDialog title="Remove this channel?" confirmLabel="Remove channel" onConfirm={() => setAsk(false)} onCancel={() => setAsk(false)}>
            Messages to it stop. The other channels stay.
          </ConfirmDialog>
        )}
        <ul className="stat-grid">
          <StatTile as="li" label="Apps running" value="11 / 12" meta="1 stopped"><Meter label="Apps running" value={11} max={12} /></StatTile>
          <StatTile as="li" label="Disk /srv" value="81 %"><Meter label="Disk /srv" value={81} tone="warn" /></StatTile>
          <StatTile as="li" label="CPU" value="21 %"><Sparkline data={CPU} /></StatTile>
        </ul>
        <Tabs label="App sections" tabs={TABS} value={tab} onChange={setTab} />
        <div className="split">
          <Panel title="Connections" actions={<Badge tone="info">3</Badge>}>
            <Table caption="Live connections" columns={COLUMNS} rows={rows} sort={sort}
              onSort={(key, dir) => setSort({ key, dir })} rowKey={(r) => r.app} />
          </Panel>
          <Panel title="Loading block" loading><p>Replaced by the skeleton.</p></Panel>
        </div>
        <Panel title="Buttons, badges, dots">
          <div className="actions row" style={{ marginTop: 0 }}>
            <Button variant="primary">Install</Button>
            <Button icon={<Check />}>Restart</Button>
            <Button variant="danger" icon={<Trash2 />}>Remove</Button>
            <Button variant="ghost">Cancel</Button>
            <Button size="sm">Small</Button>
            <Button disabled>Disabled</Button>
            <Button busy>Working</Button>
            <Button icon={<X />} aria-label="Close" />
          </div>
          <p className="actions row">{TONES.map((t) => <Badge key={t} tone={t} dot>{t}</Badge>)}<Badge>neutral</Badge></p>
          <p className="muted"><StatusDot tone="warn" label="Degraded" /> Degraded</p>
        </Panel>
        <Panel title="Alerts">
          <Alert tone="ok">Restart of sonarr finished. 11 of 12 apps running.</Alert>
          <Alert tone="warn" label="Tunnel">The last probe answered 6 minutes late; verification runs on schedule.</Alert>
          <Alert tone="info">A new app image is available; nothing changes until you install it.</Alert>
          <Alert tone="neutral">This host has no external routes configured.</Alert>
          <Alert tone="fail">The backup job failed before the archive was written.</Alert>
        </Panel>
        <Panel title="Forms">
          <Field label="Config root" id={id('root')} help="Where app data lives."><Input defaultValue="/srv/hull" /></Field>
          <Field label="Subnet" id={id('subnet')} error="10.89.0.0/33 is not a valid prefix."><Input defaultValue="10.89.0.0/33" /></Field>
          <Field label="IPv6 mode" id={id('v6')} help="How containers get an IPv6 address."><Select options={MODES} defaultValue="routed" /></Field>
          <Toggle label="Auto-update" defaultChecked />
          <Toggle label="Shell access (disabled)" disabled />
        </Panel>
        <Panel title="Toolbar, key-value, empty, skeleton">
          <Toolbar label="Filters">
            <Input aria-label="Search apps" placeholder="Search apps" value={search} onChange={(e) => setSearch(e.target.value)} />
            <Segmented label="Show" value={filter} options={FILTERS} onChange={setFilter} />
            <span className="spacer" />
            <Button icon={<Search />}>Search</Button>
          </Toolbar>
          <KeyValue label="Details" items={[
            { term: 'Image', value: 'registry.example.com/sonarr:4.0.10' },
            { term: 'Address', value: '10.89.0.12, 2001:db8:89::12' },
            { term: 'Ports', value: '8989/tcp' },
          ]} />
          <EmptyState title="No backups yet" action={<Button variant="primary">Run a backup</Button>}>
            Run one now or wait for the nightly set.
          </EmptyState>
          <Skeleton lines={2} width="70%" />
        </Panel>
        <div className="split">
          <Panel title="Empty table"><Table columns={COLUMNS} rows={[]} empty="No connections" /></Panel>
          <Panel title="Icons">
            <p className="actions row" style={{ marginTop: 0 }}>
              {Object.entries(Icons).map(([name, Icon]) => <Icon key={name} />)}
            </p>
          </Panel>
        </div>
        <Panel title="Log view and toast">
          <LogView label="Log of sonarr" lines={[
            { text: '[info] Sonarr started on port 8989' },
            { text: '[warn] indexer prowlarr timed out', stream: 'stderr', meta: 'retrying' },
          ]} />
          <Toasts>
            <Toast tone="ok" onDismiss={() => setShow(false)}>Restart of sonarr finished.</Toast>
            <Toast tone="fail">The port 8080 is already taken.</Toast>
          </Toasts>
          {!show && <p className="muted">Toast dismissed.</p>}
        </Panel>
        <Panel title="Tokens">
          <p className="actions row" style={{ marginTop: 0 }}>
            {SWATCHES.map((s) => (
              <span key={s} title={`--${s}`} style={{ width: 56, height: 20, borderRadius: 'var(--r-sm)', border: '1px solid var(--edge)', background: `var(--${s})` }} />
            ))}
          </p>
          <p className="muted" style={{ fontSize: 'var(--fs-xs)' }}>12 / 13 / 14 base / 16 / 18 / 22 px, titles 38, 4 px grid, radii 10 / 14 / 20, cards 24.</p>
        </Panel>
      </div>
    </section>
  )
}

export default function StyleGuide() {
  return (
    <main className="stack" style={{ gap: 'var(--sp-6)' }}>
      <Gallery theme="dark" />
      <Gallery theme="light" />
    </main>
  )
}
