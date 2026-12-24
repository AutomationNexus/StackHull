/* The dashboard: how the server is in one sentence, what needs the operator, the apps, the host, and what comes next.
   The page owns the reads (one `useApi` per route, all loaded once and refreshed on focus) and hands each block its own.
   The only interval is `useHostStats`'s `/api/system/stats` poll; `useSystemInfo` and `useAttention` are the shell's
   pollers, reused. */
import { useMemo } from 'react'
import type { Schemas } from '../api/client'
import { useApi } from '../api/useApi'
import { useAuth } from '../auth/context'
import { Alert } from '../components/ui/Alert'
import { useAttention } from '../hooks/useAttention'
import { useHostStats } from '../hooks/useHostStats'
import { useSystemInfo } from '../hooks/useSystemInfo'
import { ActivityPanel } from './dashboard/ActivityPanel'
import { AppsPanel } from './dashboard/AppsPanel'
import { ChecklistPanel } from './dashboard/ChecklistPanel'
import { ComingUp } from './dashboard/ComingUp'
import { ForwardsPanel } from './dashboard/ForwardsPanel'
import { Hero } from './dashboard/Hero'
import { HostPanel } from './dashboard/HostPanel'
import { NeedsYou } from './dashboard/NeedsYou'

/** More rows than the feed shows: several records can be one event. */
const ACTIVITY = '/api/activity?limit=40&exclude_actor=scheduler'
/** Every read on this page refreshes when the operator comes back to it. */
const REFRESH_ON_FOCUS = { focusRefresh: true } as const

export function Dashboard() {
  const apps = useApi<Schemas['AppList']>('/api/apps?installed=true', REFRESH_ON_FOCUS)
  const updates = useApi<Schemas['UpdateOut'][]>('/api/updates', REFRESH_ON_FOCUS)
  const certs = useApi<Schemas['CertOut'][]>('/api/certs', REFRESH_ON_FOCUS)
  const schedules = useApi<Schemas['ScheduleOut'][]>('/api/system/schedules', REFRESH_ON_FOCUS)
  const backups = useApi<Schemas['BackupOut'][]>('/api/backups', REFRESH_ON_FOCUS)
  const activity = useApi<Schemas['ActivityList']>(ACTIVITY, REFRESH_ON_FOCUS)
  const { hostName } = useAuth()
  const attention = useAttention()
  const info = useSystemInfo()
  const stats = useHostStats()
  const names = useMemo(() => new Map((apps.data?.apps ?? []).map((a) => [a.id, a.name])), [apps.data])
  const autoUpdates = new Set((updates.data ?? []).filter((r) => r.auto_update_effective).map((r) => r.app)).size

  return (
    <div className="dashboard">
      <h1 className="sr-only">Dashboard</h1>
      <Hero attention={attention} apps={apps} updates={updates} certs={certs} backups={backups} hostName={hostName}
        uptimeSeconds={stats.data?.host.uptime_seconds} />
      <NeedsYou attention={attention} names={names} />
      {updates.error && <Alert tone="fail" label="Updates:">{updates.error}</Alert>}
      {certs.error && <Alert tone="fail" label="Certificates:">{certs.error}</Alert>}
      <ChecklistPanel />
      <ForwardsPanel />
      <AppsPanel apps={apps} stats={stats} />
      <div className="dash-lower">
        <HostPanel stats={stats} info={info} updates={updates} certs={certs} />
        <div className="dash-side">
          <ComingUp schedules={schedules} backups={backups} info={info} autoUpdates={autoUpdates} />
          <ActivityPanel activity={activity} backups={backups.data} names={names} />
        </div>
      </div>
    </div>
  )
}
