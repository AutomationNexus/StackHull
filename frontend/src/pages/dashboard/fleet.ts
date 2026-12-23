/* The page's figures as words, kept apart from the markup: how many apps run, the one sentence of the hero, one
   app's state line, and what the scheduler does next. Nothing here claims more than the answers in hand say: a
   missing answer is "checking", a failed one is "could not", never "everything is running". */
import type { Schemas } from '../../api/client'
import type { Tone } from '../../components/ui/Badge'
import type { Tile } from './appLink'

export const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`

export interface Fleet {
  total: number
  running: number
  stopped: number
  /** `partial` (some containers are up), or running with an unhealthy container. */
  unhealthy: number
  /** Installed, but no container exists. */
  missing: number
}

export function fleetOf(apps: readonly Schemas['AppSummary'][]): Fleet {
  const count = (test: (a: Schemas['AppSummary']) => boolean) => apps.filter(test).length
  return {
    total: apps.length,
    running: count((a) => a.state === 'running'),
    stopped: count((a) => a.state === 'stopped'),
    unhealthy: count((a) => a.state === 'partial' || (a.state === 'running' && a.unhealthy)),
    missing: count((a) => a.installed && a.state === 'absent'),
  }
}

/** "3 of 5 apps are running, 1 is stopped and 1 is missing." */
export function fleetSentence(f: Fleet): string {
  if (f.total === 0) return 'No app is installed yet.'
  const rest = [
    f.stopped > 0 && `${f.stopped} stopped`,
    f.unhealthy > 0 && `${f.unhealthy} not healthy`,
    f.missing > 0 && `${f.missing} missing`,
  ].filter((s) => s !== false)
  const head = f.running === f.total
    ? f.total === 1 ? 'Your app is running' : `All ${f.total} apps are running`
    : `${f.running} of ${plural(f.total, 'app')} ${f.running === 1 || f.total === 1 ? 'is' : 'are'} running`
  return `${head}${rest.length > 0 ? `: ${rest.join(', ')}` : ''}.`
}

export type HeroState = 'loading' | 'urgent' | 'error' | 'quiet'

/** The hero's sentence and pill. `fleet` is undefined until the app list has answered once; after a failed refresh it is
    the last answer, which proves nothing about now. */
export function verdict({ state, urgent, fleet, appsFailed }: {
  state: HeroState
  urgent: number
  fleet: Fleet | undefined
  appsFailed: boolean
}): { title: string; pill: string; tone: Tone } {
  if (state === 'urgent') return { title: `${plural(urgent, 'thing')} ${urgent === 1 ? 'needs' : 'need'} you`, pill: 'Needs you', tone: 'warn' }
  if (state === 'error') return { title: 'Could not check your server', pill: 'Not checked', tone: 'fail' }
  if (state === 'loading' || (!fleet && !appsFailed)) return { title: 'Checking your server', pill: 'Checking', tone: 'info' }
  if (!fleet) return { title: 'Could not read your apps', pill: 'Not checked', tone: 'fail' }
  if (appsFailed) return { title: 'Could not refresh your apps', pill: 'Not checked', tone: 'warn' }
  if (fleet.total === 0) return { title: 'Ready for your first app', pill: 'All good', tone: 'ok' }
  if (fleet.unhealthy > 0 || fleet.missing > 0) return { title: 'Not everything is running', pill: 'Look at your apps', tone: 'warn' }
  if (fleet.running < fleet.total) return { title: 'Nothing needs you', pill: 'All good', tone: 'ok' }
  return { title: 'Everything is running', pill: 'All good', tone: 'ok' }
}

/** Nothing of the app is up, so the verb is Start and its address would only answer with an error. */
export const canStart = (a: Pick<Tile, 'state'>) => a.state === 'stopped' || a.state === 'absent'

/** The tile's state line. The word always sits beside the dot. */
export function tileStatus(a: Pick<Tile, 'state' | 'unhealthy'>): { text: string; tone: Tone } {
  switch (a.state) {
    case 'running': return a.unhealthy ? { text: 'Not healthy', tone: 'warn' } : { text: 'Running', tone: 'ok' }
    case 'partial': return { text: 'Partly running', tone: 'warn' }
    case 'stopped': return { text: 'Stopped', tone: 'fail' }
    default: return { text: 'Missing', tone: 'fail' }
  }
}

/** The host's uptime in its largest unit: "up 12 days". */
export function uptime(seconds: number | null | undefined): string | null {
  if (seconds == null || seconds < 0) return null
  if (seconds < 3600) return `up ${Math.max(1, Math.floor(seconds / 60))} min`
  if (seconds < 86_400) return `up ${plural(Math.floor(seconds / 3600), 'hour')}`
  return `up ${plural(Math.floor(seconds / 86_400), 'day')}`
}

const DAY = 86_400_000
const clock = (d: Date) => `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
const midnight = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime()
const WEEKDAYS = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday']
const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December']

/** A coming moment in the operator's own time: "Tonight, 03:00". The exact UTC stamp belongs in the tooltip. */
export function moment(iso: string, now: Date = new Date()): string {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  if (d.getTime() <= now.getTime()) return 'Now'
  const days = Math.round((midnight(d) - midnight(now)) / DAY)
  const at = clock(d)
  if (days === 0) return `${d.getHours() >= 18 ? 'Tonight' : 'Today'}, ${at}`
  if (days === 1) return `${d.getHours() < 6 && now.getHours() >= 9 ? 'Tonight' : 'Tomorrow'}, ${at}`
  if (days < 7) return `${WEEKDAYS[d.getDay()]}, ${at}`
  return `${d.getDate()} ${MONTHS[d.getMonth()]}, ${at}`
}

/** The newest set by `started_at`, whatever order the API sends. */
export const newestBackup = (sets: readonly Schemas['BackupOut'][] | undefined): Schemas['BackupOut'] | undefined =>
  [...(sets ?? [])].sort((a, b) => b.started_at.localeCompare(a.started_at))[0]

const BACKUP_PROBLEMS: ReadonlyMap<string, { text: string; tone: Tone }> = new Map([
  ['failed', { text: 'Failed', tone: 'fail' }],
  ['partial', { text: 'Partial', tone: 'warn' }],
  ['interrupted', { text: 'Interrupted', tone: 'warn' }],
  ['incomplete', { text: 'Not finished', tone: 'warn' }], // also while the backup runs
])

/** What is wrong with a backup set, or `null` for a good one. A status this page does not know is shown as it is. */
export const backupProblem = (set: Pick<Schemas['BackupOut'], 'status'>): { text: string; tone: Tone } | null =>
  set.status === 'ok' ? null : BACKUP_PROBLEMS.get(set.status) ?? { text: set.status, tone: 'warn' }

export interface Upcoming {
  name: string
  title: string
  at: string
  to: string
}

/**
 * The runs an operator plans around, soonest first. The auto-update window is always registered, also when no app may
 * use it, so it is listed only while an app does; otherwise the next look for updates stands in for it.
 */
export function upcoming(schedules: readonly Schemas['ScheduleOut'][], autoUpdates: number): Upcoming[] {
  const updates = autoUpdates > 0
    ? { name: 'updates.auto_apply', title: `Automatic updates of ${plural(autoUpdates, 'app')}`, to: '/settings/updates' }
    : { name: 'updates.check', title: 'Look for app updates', to: '/settings/updates' }
  const wanted = [
    { name: 'backups.run', title: 'Backup of all apps', to: '/settings/backups' },
    updates,
    { name: 'certs.check', title: 'Certificate check', to: '/settings/certificates' },
  ]
  const out: Upcoming[] = []
  for (const w of wanted) {
    const at = schedules.find((s) => s.name === w.name)?.next_run
    if (at) out.push({ ...w, at })
  }
  return out.sort((a, b) => Date.parse(a.at) - Date.parse(b.at))
}
