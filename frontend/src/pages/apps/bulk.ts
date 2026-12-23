/* One action for several apps: what each app would get, and the request that does it. Every app is its own job through
   the same routes as its own page. The plan is read before the question is asked, so the question can carry the same
   warnings the single actions show. */
import { api, describeError, post, type Schemas } from '../../api/client'
import { shortDigest } from '../../components/updates/digest'
import { applyBody, BLOCKED_HINT, confirmKind, hasPending, MAJOR_NOTE, noticeText, RISK_LABEL, UNVERIFIED_NOTE } from '../../components/updates/versions'
import type { Tile } from '../dashboard/appLink'

export type BulkVerb = 'restart' | 'stop' | 'update'

/** One container's update, with the same facts the app's own page shows (OfferSummary). */
export interface BulkOffer {
  container: string
  /** "1.0 → 2.0" */
  move: string
  /** A known breaking change or a required migration. */
  risk?: { label: string; note: string }
  /** Why it is blocked, held or in quarantine, and what happened to it last. */
  notes: string[]
  notesUrl?: string | null
}

export interface BulkItem {
  id: string
  name: string
  /** What to know before saying yes. */
  warnings: string[]
  /** For an update: what each container moves to. */
  offers?: BulkOffer[]
  /** Why this app is left alone; it then gets no request. */
  skip?: string
  send?: () => Promise<{ jobId: number | null; note?: string | null }>
}

async function lifecycle(verb: 'restart' | 'stop', app: Tile): Promise<BulkItem> {
  const item = { id: app.id, name: app.name }
  // The server's restart starts a stopped app without recording that it should run, so nothing would watch it.
  if (app.state === 'stopped' || app.state === 'absent') {
    return { ...item, warnings: [], skip: verb === 'restart' ? 'not running; use Start' : app.state === 'stopped' ? 'already stopped' : 'not running' }
  }
  try {
    const d = await api<Schemas['AppDependents']>(`/api/apps/${app.id}/dependents`)
    return {
      ...item,
      warnings: [
        ...(d.required_by.length ? [`Needed by: ${d.required_by.join(', ')}`] : []),
        ...(d.linked_by.length ? [`Linked apps that lose it: ${d.linked_by.join(', ')}`] : []),
      ],
      // `confirm` only where the question showed a dependent: one that appears later is still refused by the server
      send: async () => ({
        jobId: (await post<Schemas['JobAccepted']>(`/api/apps/${app.id}/${verb}${d.confirm_required ? '?confirm=true' : ''}`)).job_id,
      }),
    }
  } catch (e) {
    return { ...item, warnings: [], skip: `could not check which apps need it (${describeError(e)})` }
  }
}

function offerOf(r: Schemas['UpdateOut']): BulkOffer {
  const tag = r.available_tag
  return {
    container: r.container,
    move: tag ? `${r.current_tag} → ${tag}` : `${r.current_tag} digest ${shortDigest(r.current_digest)} → ${shortDigest(r.available_digest)}`,
    risk: tag && r.risk ? { label: RISK_LABEL[r.risk.kind], note: r.risk.note } : undefined,
    notes: [
      r.blocked_reason && `${tag ? 'Blocked' : 'A newer version exists but is blocked'}: ${r.blocked_reason} ${BLOCKED_HINT}`,
      r.quarantined_until && `Quarantined until ${r.quarantined_until}.`,
      r.held_tag && `Held at ${r.held_tag}.`,
      r.notice && noticeText(r.notice),
    ].filter((s): s is string => !!s),
    notesUrl: r.release_notes_url,
  }
}

function update(app: Tile, all: Schemas['UpdateOut'][]): BulkItem {
  const rows = all.filter((r) => r.app === app.id)
  const item = { id: app.id, name: app.name, warnings: [] }
  if (!rows.some(hasPending)) return { ...item, skip: 'no update is waiting' }
  const kind = confirmKind(rows)
  // an untested version is a decision about one app, with its release notes read: never part of a batch
  if (kind?.includes('untested')) return { ...item, skip: 'the update includes a version that is not tested yet; update it from its own page' }
  return {
    ...item,
    warnings: [...(kind?.includes('major') ? [MAJOR_NOTE] : []), ...(kind?.includes('unverified') ? [UNVERIFIED_NOTE] : [])],
    offers: rows.filter((r) => r.available_tag || r.available_digest).map(offerOf),
    send: async () => {
      const out = await post<Schemas['ApplyAccepted']>('/api/updates/apply', applyBody(app.id, kind))
      return { jobId: out.job_ids[0] ?? null, note: out.warning }
    },
  }
}

/** What the action would do for each app, in the given order. A failed read skips the app it is about and says so. */
export async function planBulk(verb: BulkVerb, apps: Tile[]): Promise<BulkItem[]> {
  if (verb !== 'update') return Promise.all(apps.map((a) => lifecycle(verb, a)))
  try {
    const rows = await api<Schemas['UpdateOut'][]>('/api/updates')
    return apps.map((a) => update(a, rows))
  } catch (e) {
    return apps.map((a) => ({ id: a.id, name: a.name, warnings: [], skip: `could not read its updates (${describeError(e)})` }))
  }
}
