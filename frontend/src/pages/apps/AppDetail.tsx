import { lazy, Suspense, useCallback, useRef, useState } from 'react'
import { useParams } from 'react-router'
import { describeError, post, type Schemas } from '../../api/client'
import { useApi } from '../../api/useApi'
import { AppIcon } from '../../components/AppIcon'
import { JobView } from '../../components/JobView'
import { ConfirmDialog } from '../../components/ui/ConfirmDialog'
import { EllipsisVertical, ExternalLink } from '../../components/ui/icons'
import { PageHeader } from '../../components/ui/PageHeader'
import { Tabs } from '../../components/ui/Tabs'
import { useStopConfirm } from '../../components/useStopConfirm'
import { tileLink } from '../dashboard/appLink'
import { stackLabel } from '../store/groups'
import { ActionMenu } from './ActionMenu'
import { Actions } from './tabs/Actions'
import { Connections } from './tabs/Connections'
import { Credentials } from './tabs/Credentials'
import { Logs } from './tabs/Logs'
import { AppStatusDot, Overview } from './tabs/Overview'
import { Settings } from './tabs/Settings'
import { SwitchSection } from './SwitchBanner'
import { GenerationUpgrade } from './GenerationUpgrade'
import { StalwartExchange } from './StalwartExchange'
import { TakeoverUndo } from './TakeoverUndo'

// xterm is large and only needed once a shell is opened, so the tab loads on demand.
const Shell = lazy(() => import('./tabs/Shell').then((m) => ({ default: m.Shell })))
const TABS = ['Overview', 'Settings', 'Connections', 'Credentials', 'Logs', 'Actions'] as const
type Tab = (typeof TABS)[number] | 'Shell'
const OPEN = ['queued', 'running']

/** The header's menu: the everyday actions at hand on every tab. Update, roll back and remove need their previews, so it leads there. */
function HeaderMenu({ app, busy, onJob, onError, onMore }: {
  app: Schemas['AppDetail']; busy: boolean; onJob: (id: number) => void; onError: (text: string | null) => void; onMore: () => void
}) {
  const stop = useStopConfirm({ appId: app.id, name: app.name, onStarted: (id) => onJob(id), onError })
  const verb = async (v: 'start' | 'redeploy') => {
    onError(null)
    try {
      onJob((await post<Schemas['JobAccepted']>(`/api/apps/${app.id}/${v}`)).job_id)
    } catch (e) {
      onError(describeError(e))
    }
  }
  const off = busy || stop.busy
  return (
    <>
      <ActionMenu label={`Actions for ${app.name}`} items={[
        { label: 'Start', name: `Start ${app.name}`, disabled: off, onSelect: () => void verb('start') },
        { label: 'Stop', name: `Stop ${app.name}`, disabled: off, onSelect: () => void stop.act('stop') },
        { label: 'Restart', name: `Restart ${app.name}`, disabled: off, onSelect: () => void stop.act('restart') },
        { label: 'Redeploy', name: `Redeploy ${app.name}`, disabled: off, onSelect: () => void verb('redeploy') },
        { label: 'Update, roll back or remove…', onSelect: onMore },
      ]}><EllipsisVertical /></ActionMenu>
      {stop.dialog}
    </>
  )
}

export function AppDetail() {
  const { id = '' } = useParams()
  const app = useApi<Schemas['AppDetail']>(`/api/apps/${id}`)
  // Where Open goes: only the list of installed apps carries an app's address. A failed read just leaves Open out.
  const list = useApi<Schemas['AppList']>('/api/apps?installed=true')
  // Read on every visit (never cached across a toggle); a failed read just leaves the tab out.
  const auth = useApi<Schemas['AuthSettingsResponse']>('/api/settings/auth')
  // The stack's title for the summary and the Overview; a failed read just shows the group id.
  const stacks = useApi<Schemas['StackList']>('/api/stacks')
  const shellOn = auth.data?.values.shell_enabled === true
  const [tab, setTab] = useState<Tab>('Overview')
  const [jobId, setJobId] = useState<number | null>(null)
  const [ended, setEnded] = useState<number | null>(null)
  const [error, setError] = useState<string | null>(null)
  const dirty = useRef(false) // the Settings tab has unsaved edits
  const onDirty = useCallback((v: boolean) => { dirty.current = v }, [])
  const [leaving, setLeaving] = useState<Tab | null>(null)
  const go = (t: Tab) => {
    if (t === tab) return
    if (dirty.current) setLeaving(t)
    else setTab(t)
  }

  const a = app.data
  // A job already queued/running at load is followed too, so the buttons re-enable when it ends.
  const open = a?.last_job && OPEN.includes(a.last_job.status) ? a.last_job.id : null
  const watched = jobId ?? open
  const busy = watched !== null && watched !== ended
  const listed = a?.installed ? list.data?.apps.find((x) => x.id === a.id) : undefined
  const link = listed ? tileLink(listed) : null
  const stack = a ? stackLabel(a.group, stacks.data?.stacks) : ''
  const tabs = [...TABS, ...(shellOn ? (['Shell'] as const) : [])].map((t) => ({ id: t, label: t }))
  return (
    <div className="app-detail">
      <PageHeader
        back={{ to: '/apps', label: 'Installed apps' }}
        icon={<AppIcon id={id} name={a?.name} hasIcon={a?.has_icon} />}
        title={a?.name ?? id}
        status={a && <AppStatusDot app={a} />}
        summary={stack || undefined}
        actions={a && (
          <>
            {link && <a className="btn btn-primary" href={link} target="_blank" rel="noreferrer"><ExternalLink /><span>{`Open ${a.name}`}</span></a>}
            {a.installed && <HeaderMenu app={a} busy={busy} onJob={setJobId} onError={setError} onMore={() => go('Actions')} />}
          </>
        )}
      />
      {error && <p role="alert">{error}</p>}
      {app.error && <p role="alert">{app.error}</p>}
      {a && (
        <>
          <SwitchSection key={ended} appId={a.id} installed={a.installed} busy={busy} onJob={setJobId} />
          {a.installed && <GenerationUpgrade ended={ended} appId={a.id} busy={busy} onJob={setJobId} />}
          <Tabs label="App sections" tabs={tabs} value={tab} onChange={(t) => go(t as Tab)} />
          <div role="tabpanel" aria-label={tab}>
            {tab === 'Overview' && <Overview app={a} stack={stack} busy={busy} onJob={setJobId} />}
            {tab === 'Actions' && <Actions app={a} busy={busy} onJob={setJobId} />}
            {tab === 'Actions' && <TakeoverUndo key={`${a.id}-${ended}`} app={a} busy={busy} onJob={setJobId} />}
            {tab === 'Settings' && <Settings key={a.id} app={a} busy={busy} ended={ended} onDirty={onDirty} onJob={setJobId} onChanged={app.reload} />}
            {tab === 'Settings' && a.id === 'stalwart' && a.installed && <StalwartExchange key={ended} busy={busy} onJob={setJobId} />}
            {tab === 'Connections' && <Connections key={ended} app={a} busy={busy} onJob={setJobId} />}
            {tab === 'Logs' && <Logs key={a.id} app={a} />}
            {tab === 'Shell' && shellOn && <Suspense fallback={<p>Loading...</p>}><Shell key={a.id} app={a} /></Suspense>}
            {tab === 'Credentials' && <Credentials key={ended} app={a} busy={busy} onJob={setJobId} />}
          </div>
        </>
      )}
      {leaving && (
        <ConfirmDialog title="Leave without saving?" confirmLabel="Leave" cancelLabel="Stay"
          onConfirm={() => { setTab(leaving); setLeaving(null) }} onCancel={() => setLeaving(null)}>
          <p>The changes on the Settings tab are not saved yet.</p>
        </ConfirmDialog>
      )}
      {watched !== null && (
        <JobView key={watched} jobId={watched} onEnd={() => { setEnded(watched); app.reload(); list.reload() }} />
      )}
    </div>
  )
}
