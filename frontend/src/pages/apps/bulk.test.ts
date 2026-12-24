import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { BLOCKED_HINT, MAJOR_NOTE } from '../../components/updates/versions'
import { res, sent, sentCount, stubFetch } from '../../test/helpers'
import type { Tile } from '../dashboard/appLink'
import { planBulk } from './bulk'

beforeEach(() => { document.cookie = 'hull_csrf=tok' })
afterEach(() => vi.unstubAllGlobals())

const APPS = [{ id: 'plex', name: 'Plex' }, { id: 'radarr', name: 'Radarr' }] as Tile[]
const row = (app: string, extra: Record<string, unknown> = {}) => ({ app, container: app, current_tag: '1', current_digest: null, available_digest: null, held_digest: null,
  available_tag: null, held_tag: null, untested_tag: null, bump: null, notice: null, release_notes_url: null, ...extra })

test('a restart confirms only for an app that others need', async () => {
  const f = stubFetch({
    'GET /api/apps/plex/dependents': res({ app: 'plex', required_by: [], linked_by: ['radarr'], confirm_required: true }),
    'GET /api/apps/radarr/dependents': res({ app: 'radarr', required_by: [], linked_by: [], confirm_required: false }),
    'POST /api/apps/plex/restart?confirm=true': res({ job_id: 1 }, 202),
    'POST /api/apps/radarr/restart': res({ job_id: 2 }, 202),
  })
  const items = await planBulk('restart', APPS)
  expect(items.map((i) => i.warnings)).toEqual([['Linked apps that lose it: radarr'], []])
  expect(await items[0].send!()).toEqual({ jobId: 1 })
  expect(await items[1].send!()).toEqual({ jobId: 2 })
  expect(sentCount(f, 'POST /api/apps/radarr/restart?confirm=true')).toBe(0)
})

test('an app whose dependents cannot be read is left out, the other one is not', async () => {
  stubFetch({ 'GET /api/apps/radarr/dependents': res({ app: 'radarr', required_by: ['x'], linked_by: [], confirm_required: true }) })
  const items = await planBulk('stop', APPS)
  expect(items[0].skip).toMatch(/could not check which apps need it/)
  expect(items[0].send).toBeUndefined()
  expect(items[1].warnings).toEqual(['Needed by: x'])
  expect(items[1].send).toBeDefined()
})

test('an update carries the major warning and its acknowledgement; no update means no request', async () => {
  const f = stubFetch({
    'GET /api/updates': res([row('plex', { available_tag: '2', bump: 'major', release_notes_url: 'https://example.com/notes' }), row('radarr')]),
    'POST /api/updates/apply': res({ job_ids: [7] }, 202),
  })
  const items = await planBulk('update', APPS)
  expect(items[0]).toMatchObject({ warnings: [MAJOR_NOTE], offers: [{ move: '1 → 2', notesUrl: 'https://example.com/notes' }] })
  expect(items[1]).toMatchObject({ skip: 'no update is waiting' })
  expect(await items[0].send!()).toMatchObject({ jobId: 7 })
  expect(JSON.parse(sent(f, 'POST /api/updates/apply')!.body as string)).toEqual({ app: 'plex', allow_major: true })
})

test('an untested version is never part of a batch, and a failed read sends nothing', async () => {
  stubFetch({ 'GET /api/updates': res([row('plex', { available_digest: 'sha256:1', untested_tag: '3' }), row('radarr', { available_tag: '2', held_tag: '2' })]) })
  const items = await planBulk('update', APPS)
  expect(items[0].skip).toMatch(/not tested yet/)
  expect(items[1].skip).toBe('no update is waiting') // the held version is not offered again
  stubFetch({ 'GET /api/updates': res({ code: 'internal', message: 'broken' }, 500) })
  expect((await planBulk('update', APPS)).every((i) => /could not read its updates/.test(i.skip ?? '') && !i.send)).toBe(true)
})

const inState = (...states: string[]) => states.map((state) => ({ id: state, name: state, state })) as Tile[]

test('Restart leaves out an app that is not running, Stop one that is already down; neither gets a request', async () => {
  const f = stubFetch(Object.fromEntries(['running', 'partial'].map((s) =>
    [`GET /api/apps/${s}/dependents`, res({ app: s, required_by: [], linked_by: [], confirm_required: false })])))
  const apps = inState('running', 'partial', 'stopped', 'absent')
  const restart = await planBulk('restart', apps)
  expect(restart.map((i) => i.skip)).toEqual([undefined, undefined, 'not running; use Start', 'not running; use Start'])
  expect(restart.map((i) => !!i.send)).toEqual([true, true, false, false])
  const stop = await planBulk('stop', apps)
  expect(stop.map((i) => i.skip)).toEqual([undefined, undefined, 'already stopped', 'not running'])
  expect(stop.map((i) => !!i.send)).toEqual([true, true, false, false])
  expect(sentCount(f, 'GET /api/apps/stopped/dependents') + sentCount(f, 'GET /api/apps/absent/dependents')).toBe(0)
})

test('an update carries what the app page says about each container: the move, the risk, the notes link and what holds it', async () => {
  stubFetch({ 'GET /api/updates': res([
    row('plex', { container: 'db', available_tag: '2', bump: 'minor', release_notes_url: 'https://example.com/db',
      risk: { kind: 'migration', note: 'Export the database first.' } }),
    row('plex', { container: 'web', current_digest: 'sha256:aaaaaaaaaaaaaaaa', available_digest: 'sha256:bbbbbbbbbbbbbbbb',
      blocked_reason: 'needs a newer StackHull', quarantined_until: '2026-01-02', notice: { kind: 'failed', message: 'The last try failed', error_class: null } }),
    row('plex', { container: 'cache' }),
    row('radarr', { available_tag: '3', bump: 'minor', risk: { kind: 'breaking', note: 'The settings file changes.' }, blocked_reason: 'known break' }),
  ]) })
  const [plex, radarr] = await planBulk('update', APPS)
  expect(plex.send).toBeDefined()
  expect(plex.offers).toEqual([
    { container: 'db', move: '1 → 2', risk: { label: 'Migration required:', note: 'Export the database first.' }, notes: [], notesUrl: 'https://example.com/db' },
    { container: 'web', move: '1 digest aaaaaaaaaaaa → bbbbbbbbbbbb', risk: undefined, notesUrl: null, notes: [
      `A newer version exists but is blocked: needs a newer StackHull ${BLOCKED_HINT}`, 'Quarantined until 2026-01-02.', 'The last try failed'] },
  ])
  expect(radarr.offers).toMatchObject([{ risk: { label: 'Breaking change:' }, notes: [`Blocked: known break ${BLOCKED_HINT}`] }])
})
