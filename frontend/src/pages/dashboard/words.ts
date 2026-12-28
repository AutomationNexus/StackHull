/* Machine names as plain words: the scheduler's task names and the audit log's action names. Both lists are
   open-ended (a newer server adds names), so every lookup is a Map with a readable fallback, never an object
   (a name of "constructor" must read as unknown) and never an empty line. */
import type { Schemas } from '../../api/client'
import type { Tone } from '../../components/ui/Badge'

const sentence = (s: string) => s.charAt(0).toUpperCase() + s.slice(1)

/** An unknown machine name, readable: `edge.new_thing` is "Edge new thing". */
export const plainName = (name: string): string => sentence(name.replace(/[._:]+/g, ' ').trim())

const TASKS: ReadonlyMap<string, string> = new Map([
  ['adguard.dot_reconcile', 'Check the encrypted DNS setup'],
  ['app.list_sync', 'Add new titles from your lists'],
  ['app.list_watch', 'Look after the series from your lists'],
  ['app.pcd_check', 'Check the database profiles of apps'],
  ['auth.login_guard', 'Check the sign-in guard'],
  ['auth.login_policy', 'Check the sign-in rules'],
  ['backups.run', 'Back up all apps'],
  ['certs.check', 'Check and renew certificates'],
  ['certs.record_retry', 'Retry certificates that waited for DNS'],
  ['certs.safety_net', 'Second check of certificates'],
  ['credentials.verify', 'Test saved credentials'],
  ['dns.reconcile', 'Check DNS records'],
  ['docker.watch', 'Watch the containers'],
  ['edge.reconcile', 'Check web addresses'],
  ['health.sweep', 'Check the health of all apps'],
  ['jobs.prune', 'Clear old jobs'],
  ['links.restart_watch', 'Watch linked apps after a restart'],
  ['links.sync', 'Check the links between apps'],
  ['mounts.reconcile', 'Check mounted folders'],
  ['net.forward_check', 'Test the port forwards'],
  ['net.grant_expire', 'End network access that has run out'],
  ['net.segment.retry', 'Retry the network move'],
  ['net.stack_reconcile', 'Check the stack networks'],
  ['observe.loki_netns', 'Check the log collector'],
  ['observe.receipts_flush', 'Send waiting monitoring reports'],
  ['observe.sync_retry', 'Retry the monitoring setup'],
  ['storage.copy_tag', 'Tag titles that can be streamed'],
  ['storage.virtual_library', 'Keep local files before streamed titles in Plex'],
  ['switch.expiry', 'Check for rollback windows that have ended'],
  ['system.drift_check', 'Look for changes made by hand'],
  ['system.stats_sample', 'Measure host use'],
  ['updates.auto_apply', 'Install app updates'],
  ['updates.check', 'Look for app updates'],
  ['updates.digest', 'Send the update summary'],
  ['updates.self_auto_apply', 'Update StackHull itself'],
  ['vpn.ipv6_watch', 'Check IPv6 over the VPN'],
  ['vpn.self_heal', 'Repair the VPN connection'],
])

export const taskName = (name: string): string => TASKS.get(name) ?? plainName(name)

/** One line of the activity feed. `topic` and `job` tell two records of the same event apart from two events. */
export interface FeedEvent {
  id: string
  ts: string
  text: string
  tone: Tone
  /** What the audit log calls it, and who did it: kept for the line's tooltip. */
  source: string
  topic: string
  job: number | null
  /** Of two records of one event the higher one is shown: a job row, then the domain's own row, then the backup set. */
  rank: number
}

/** A job kind: what it reads as once done, while it runs, and the topic it shares with a domain action. */
type JobWords = { done: string; doing: string; topic?: string; tone?: Tone }
const job = (done: string, doing: string, topic?: string, tone?: Tone): JobWords => ({ done, doing, topic, tone })

// `{s}` is the target: the app's own name where it is known, else the word the server sent.
const JOBS: ReadonlyMap<string, JobWords> = new Map([
  ['auth.login_policy', job('Sign-in rules checked', 'Checking the sign-in rules')],
  ['mounts.reconcile', job('Mounted folders checked', 'Checking the mounted folders')],
  ['net.stack_reconcile', job('Stack networks checked', 'Checking the stack networks')],
  ['app.close_ports', job('Ports of {s} closed', 'Closing the ports of {s}')],
  ['app.generation_upgrade', job('Setup of {s} brought up to date', 'Bringing the setup of {s} up to date')],
  ['app.install', job('{s} installed', 'Installing {s}')],
  ['app.list_sync', job('Lists checked for new titles', 'Checking the lists for new titles')],
  ['app.list_watch', job('Series from the lists checked', 'Checking the series from the lists')],
  ['app.pcd_check', job('Database profiles checked', 'Checking the database profiles')],
  ['app.redeploy', job('{s} set up again', 'Setting up {s} again')],
  ['app.remove', job('{s} removed', 'Removing {s}', 'app.removed', 'info')],
  ['app.restart', job('{s} restarted', 'Restarting {s}')],
  ['app.start', job('{s} started', 'Starting {s}')],
  ['app.stop', job('{s} stopped', 'Stopping {s}', undefined, 'info')],
  ['app.switch', job('{s} switched', 'Switching {s}')],
  ['app.takeover_undo', job('Takeover of {s} undone', 'Undoing the takeover of {s}')],
  ['backup.restore', job('Backup restored', 'Restoring a backup')],
  ['backup.run', job('Backup completed', 'Backup', 'backup')],
  ['backup.verify', job('Backup checked', 'Checking a backup')],
  ['cert.issue', job('Certificate issued', 'Getting a certificate', 'cert')],
  ['cert.safety_net', job('Certificates checked', 'Checking the certificates')],
  ['credentials.verify', job('Saved credentials tested', 'Testing the saved credentials')],
  ['dns.reconcile', job('DNS records checked', 'Checking the DNS records')],
  ['edge.apply', job('Web addresses updated', 'Updating the web addresses', 'edge')],
  ['edge.reconcile', job('Web addresses checked', 'Checking the web addresses')],
  ['edge.set_app', job('Web address of {s} updated', 'Updating the web address of {s}')],
  ['health.sweep', job('Health of all apps checked', 'Checking the health of all apps')],
  ['links.sync', job('Links between apps checked', 'Checking the links between apps')],
  ['migrate.apply', job('Import completed', 'Importing the old setup')],
  ['migrate.dryrun', job('Import tested', 'Testing the import')],
  ['migrate.finalize', job('Import finished', 'Finishing the import')],
  ['migrate.rollback', job('Import undone', 'Undoing the import')],
  ['net.forward_check', job('Port forwards tested', 'Testing the port forwards')],
  ['net.segment', job('Network move completed', 'Moving apps to their own networks', 'net.segment')],
  ['network.extra_create', job('Network added', 'Adding a network')],
  ['network.extra_delete', job('Network removed', 'Removing a network')],
  ['network.extra_update', job('Network changed', 'Changing a network')],
  ['secret.reharvest', job('Credentials of {s} read again', 'Reading the credentials of {s} again')],
  ['secret.rotate', job('Credential of {s} changed', 'Changing a credential of {s}', 'secret.rotate')],
  ['storage.copy_tag', job('Tag for streamed titles checked', 'Checking the tag for streamed titles')],
  ['storage.layout', job('Folders set up', 'Setting up the folders')],
  ['storage.library_report', job('Library report made', 'Comparing local files and streamed copies')],
  ['storage.ownership', job('Folder owners corrected', 'Correcting the folder owners')],
  ['storage.virtual_library', job('Virtual library updated', 'Updating the virtual library')],
  ['system.cleanup', job('Clean-up completed', 'Cleaning up')],
  ['system.drift_check', job('Checked for changes made by hand', 'Looking for changes made by hand')],
  ['system.self_update', job('StackHull updated', 'Updating StackHull', 'self')],
  ['system.setup', job('Setup completed', 'Setting up the server')],
  ['update.apply', job('{s} updated', 'Updating {s}', 'update')],
  ['update.check', job('Looked for app updates', 'Looking for app updates')],
  ['update.digest', job('Update summary sent', 'Sending the update summary')],
  ['update.rollback', job('{s} put back to the version before', 'Putting {s} back to the version before', 'update')],
  ['vpn.redeploy', job('VPN set up again', 'Setting up the VPN again')],
  ['vpn.verify', job('VPN tested', 'Testing the VPN')],
])

/** A domain action: its sentence, its tone and the topic it shares with a job kind. */
type ActionWords = { text: string; tone: Tone; topic?: string }
const act = (text: string, tone: Tone = 'info', topic?: string): ActionWords => ({ text, tone, topic })

const ACTIONS: ReadonlyMap<string, ActionWords> = new Map([
  ['app.auth_mode', act('Sign-in of {s} changed')],
  ['app.exposure', act('Access to {s} changed')],
  ['app.options', act('Options of {s} changed')],
  ['app.pack_removed', act('App pack {s} removed')],
  ['app.removed', act('{s} removed', 'info', 'app.removed')],
  ['apps.drift', act('{s} was changed by hand', 'warn')],
  ['auth.admin_reset', act('Admin password reset', 'warn')],
  ['auth.login', act('Signed in')],
  ['auth.login_failed', act('Sign-in failed', 'warn')],
  ['auth.recovery_code_used', act('A recovery code was used', 'warn')],
  ['auth.totp_disabled', act('Two-factor sign-in turned off', 'warn')],
  ['auth.totp_enabled', act('Two-factor sign-in turned on', 'ok')],
  ['backup.export', act('Backup exported')],
  ['backup.failed', act('Backup failed', 'fail', 'backup')],
  ['backup.restore', act('Backup restored', 'ok')],
  ['backup.restore_failed', act('Restoring a backup failed', 'fail')],
  ['backup.restore_manager', act('StackHull restored from a backup', 'ok')],
  ['backup.restore_undone', act('Undid a restore of {s} that was cut off')],
  ['backup.verify', act('Backup checked', 'ok')],
  ['backups.encryption', act('Backup encryption changed')],
  ['backups.recovery_key_saved', act('Recovery key saved', 'ok')],
  ['cert.add', act('Certificate {s} added')],
  ['cert.issued', act('Certificate {s} issued', 'ok', 'cert')],
  ['cert.remove', act('Certificate {s} removed')],
  ['cert.swapped', act('Certificate {s} replaced', 'ok')],
  ['custom_app.create', act('Custom app {s} created')],
  ['custom_app.delete', act('Custom app {s} deleted')],
  ['custom_app.update', act('Custom app {s} changed')],
  ['edge.applied', act('Web addresses updated', 'ok', 'edge')],
  ['forward.broken', act('Port forward {s} does not work', 'warn')],
  ['forward.done', act('Port forward {s} ticked off by hand')],
  ['forward.undone', act('Tick of port forward {s} removed')],
  ['forward.verified', act('Port forward {s} works', 'ok')],
  ['net.segment.done', act('Network move completed', 'ok', 'net.segment')],
  ['net.segment.partial', act('Network move only partly done', 'warn', 'net.segment')],
  ['observe.upgrade', act('Monitoring moved to the new agents')],
  ['switch.window_expired', act('The rollback window for {s} has ended', 'warn')],
  ['notify.failed', act('A notification could not be sent', 'warn')],
  ['notify.test', act('Test notification sent')],
  ['secret.replaced', act('Credential of {s} replaced')],
  ['secret.reveal', act('Credential of {s} shown')],
  ['secret.rotate', act('Credential of {s} changed', 'ok', 'secret.rotate')],
  ['secret.set', act('Credential of {s} set')],
  ['settings.update', act('Settings changed: {s}')],
  ['shell.close', act('Shell of {s} closed')],
  ['shell.open', act('Shell of {s} opened')],
  ['storage.copy_prepare', act('Preparing streamed copies has news')],
  ['system.self_rollback', act('StackHull put back to the version before', 'warn', 'self')],
  ['system.self_update', act('StackHull updated to {s}', 'ok', 'self')],
  ['update.applied', act('{s} updated', 'ok', 'update')],
  ['update.failed', act('Update of {s} failed', 'fail', 'update')],
  ['update.held', act('Update of {s} on hold')],
  ['update.interrupted', act('Update of {s} was interrupted', 'warn', 'update')],
  ['update.rollback_failed', act('Putting {s} back failed', 'fail', 'update')],
  ['update.rolled_back', act('Update of {s} failed and was undone', 'warn', 'update')],
  ['update.skipped', act('Update of {s} skipped')],
  ['updates.hold', act('Updates of {s} put on hold')],
  ['updates.policy', act('Update rules of {s} changed')],
  ['updates.unhold', act('Updates of {s} allowed again')],
  ['vpn.boot_tunnel_down', act('VPN was down after the restart', 'warn')],
  ['vpn.port_forwarded', act('VPN port changed')],
  ['vpn.self_heal', act('VPN connection repaired', 'ok')],
  ['vpn.self_heal_gave_up', act('VPN connection could not be repaired', 'fail')],
])

/** Rows that only say something else was recorded: the job behind them has its own row. */
const SILENT: ReadonlySet<string> = new Set(['schedule.run', 'notify.managed', 'forward.checked'])

/** The same routine checks the scheduler runs, started by StackHull itself after a restart: news only when they fail. */
const isRoutine = (actor: string, kind: string, phase: string, status: unknown): boolean =>
  actor === 'system' && (TASKS.has(kind) || kind === 'cert.safety_net') && (phase === 'start' || status === 'succeeded')

/** A start with no end after this long is not "running" any more; the interrupted job has its own warning. */
const RUNNING_MS = 3_600_000
/** Two records of one event with no common job id land this close together. */
const SAME_EVENT_MS = 120_000

const field = (detail: unknown, key: string): unknown =>
  typeof detail === 'object' && detail !== null ? (detail as Record<string, unknown>)[key] : undefined
const number = (v: unknown): number | null => (typeof v === 'number' ? v : null)

/** The version an update went to, when exactly one container moved to a new tag. */
function newTag(detail: unknown): string | null {
  const tags = field(detail, 'tags')
  if (typeof tags !== 'object' || tags === null) return null
  const moves = Object.values(tags)
  const tag = moves.length === 1 ? field(moves[0], 'new') : null
  return typeof tag === 'string' ? tag : null
}

function jobEvent(kind: string, phase: string, status: unknown): { text: string; tone: Tone; topic: string } {
  const known = JOBS.get(kind)
  const w = known ?? job(plainName(kind), plainName(kind))
  const topic = w.topic ?? kind
  if (phase === 'start') return { text: known ? w.doing : `${w.doing} started`, tone: 'info', topic }
  switch (status) {
    case 'failed': return { text: `${w.doing} failed`, tone: 'fail', topic }
    case 'cancelled': return { text: `${w.doing} was cancelled`, tone: 'info', topic }
    case 'interrupted': return { text: `${w.doing} was interrupted`, tone: 'warn', topic }
    default: return { text: known ? w.done : `${w.done} finished`, tone: w.tone ?? 'ok', topic }
  }
}

const JOB_ACTION = /^job\.(.+)\.(start|end)$/

/** One audit row as a sentence, or `null` for a row that repeats another one. */
export function eventOf(item: Schemas['ActivityItem'], names: ReadonlyMap<string, string>): FeedEvent | null {
  if (SILENT.has(item.action)) return null
  const subject = item.target ? names.get(item.target) ?? item.target : null
  const base = { id: String(item.id), ts: item.ts, source: `${item.action}, by ${item.actor}` }
  const done = (w: { text: string; tone: Tone; topic: string }, jobId: number | null, rank: number): FeedEvent => ({
    ...base, text: sentence(w.text.replace('{s}', () => subject ?? 'an app')), tone: w.tone,
    topic: `${w.topic}|${w.topic === 'self' || w.topic === 'cert' ? '' : item.target ?? ''}`, job: jobId, rank,
  })

  const jobId = number(field(item.detail, 'job_id')) ?? number(field(item.detail, 'job'))
  const match = JOB_ACTION.exec(item.action)
  if (match) {
    const status = field(item.detail, 'status')
    return isRoutine(item.actor, match[1], match[2], status) ? null : done(jobEvent(match[1], match[2], status), jobId, 1)
  }
  if (item.action === 'backup.run') return done({ ...backupWords(String(field(item.detail, 'status') ?? 'ok')), topic: 'backup' }, jobId, 2)

  const known = ACTIONS.get(item.action)
  if (!known) return done({ text: subject ? `${plainName(item.action)}: {s}` : plainName(item.action), tone: 'info', topic: item.action }, jobId, 2)
  const tag = item.action === 'update.applied' ? newTag(item.detail) : null
  return done({ text: tag ? `${known.text} to ${tag}` : known.text, tone: known.tone, topic: known.topic ?? item.action }, jobId, 2)
}

function backupWords(status: string): { text: string; tone: Tone } {
  if (status === 'ok') return { text: 'Backup completed', tone: 'ok' }
  if (status === 'failed') return { text: 'Backup failed', tone: 'fail' }
  if (status === 'interrupted') return { text: 'Backup was interrupted', tone: 'warn' }
  return { text: 'Backup finished with problems', tone: 'warn' }
}

/** The newest finished backup set as an event: a scheduled run is not in the feed's rows (they leave the scheduler out). */
export function backupEvent(set: Schemas['BackupOut'] | undefined, size: (n: number) => string): FeedEvent | null {
  if (!set?.finished_at) return null
  const w = backupWords(set.status)
  return {
    id: `backup-${set.id}`, ts: set.finished_at, text: set.status === 'ok' ? `${w.text}, ${size(set.size)}` : w.text, tone: w.tone,
    source: `backup set ${set.id}`, topic: 'backup|', job: null, rank: 3,
  }
}

const sameEvent = (a: FeedEvent, b: FeedEvent) => a.topic === b.topic && (
  a.job !== null && b.job !== null
    ? a.job === b.job
    : a.tone === b.tone && Math.abs(Date.parse(a.ts) - Date.parse(b.ts)) <= SAME_EVENT_MS)

/**
 * The feed: newest first, one line per event. A job leaves up to three rows (its start, its end and the domain's own
 * record); the most telling one is kept. A start is shown only while its end is missing and it is recent.
 */
export function feedOf(items: readonly Schemas['ActivityItem'][], names: ReadonlyMap<string, string>,
  backup: FeedEvent | null = null, now: number = Date.now()): FeedEvent[] {
  const out: FeedEvent[] = []
  const starts = new Set(items.filter((i) => JOB_ACTION.exec(i.action)?.[2] === 'start').map((i) => String(i.id)))
  const events = [...(backup ? [backup] : []), ...items.map((i) => eventOf(i, names)).filter((e) => e !== null)]
    .sort((a, b) => Date.parse(b.ts) - Date.parse(a.ts))
  for (const e of events) {
    const start = starts.has(e.id)
    if (start && now - Date.parse(e.ts) > RUNNING_MS) continue
    if (start && e.job !== null && events.some((o) => o !== e && o.job === e.job)) continue
    const at = out.findIndex((o) => sameEvent(o, e))
    if (at < 0) out.push(e)
    else if (e.rank > out[at].rank) out[at] = { ...e, ts: out[at].ts }
  }
  return out
}
