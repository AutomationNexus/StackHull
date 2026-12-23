/* One action for several apps: what each app would get, and the request that does it. Every app is its own job through
   the same routes as its own page. The plan is read before the question is asked, so the question can carry the same
   warnings the single actions show. */
import { api, describeError, post, type Schemas } from '../../api/client'
import { applyBody, confirmKind, hasPending, MAJOR_NOTE, UNVERIFIED_NOTE } from '../../components/updates/versions'
import type { Tile } from '../dashboard/appLink'

export type BulkVerb = 'restart' | 'stop' | 'update'

export interface BulkItem {
  id: string
  name: string
  /** What to know before saying yes. */
  warnings: string[]
  notesUrl?: string | null
  /** Why this app is left alone; it then gets no request. */
  skip?: string
  send?: () => Promise<{ jobId: number | null; note?: string | null }>
}

async function lifecycle(verb: 'restart' | 'stop', app: Tile): Promise<BulkItem> {
  const item = { id: app.id, name: app.name }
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
    notesUrl: kind ? rows.find((r) => r.release_notes_url)?.release_notes_url : null,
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
