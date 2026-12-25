import { act, renderHook } from '@testing-library/react'
import { beforeEach, expect, test, vi } from 'vitest'
import { ApiError } from '../api/client'
import { sameValue, useSettingsForm, type SettingsSection } from './useSettingsForm'

type V = { zone: string; hosts: string[]; port: number }
const SAVED: V = { zone: 'UTC', hosts: ['a'], port: 80 }

const save = { basics: vi.fn(), net: vi.fn() }
const sections: SettingsSection<V>[] = [
  { id: 'basics', label: 'Basics', keys: ['zone'], save: save.basics },
  { id: 'net', label: 'Network', keys: ['hosts', 'port'], save: save.net, consequence: (k) => (k.includes('port') ? 'Restarts Traefik.' : undefined) },
]
beforeEach(() => { save.basics.mockReset().mockResolvedValue(undefined); save.net.mockReset().mockResolvedValue(undefined) })

function form(over: Partial<Parameters<typeof useSettingsForm<V>>[0]> = {}) {
  return renderHook(({ saved }) => useSettingsForm<V>({ sections, defaults: { port: 443 }, ...over, saved }), { initialProps: { saved: SAVED } })
}

test('sameValue compares content, not references or key order', () => {
  expect(sameValue({ a: [1, 2], b: null }, { b: null, a: [1, 2] })).toBe(true)
  expect(sameValue([1], { 0: 1 })).toBe(false)
  expect(sameValue({ a: 1 }, { b: 1 })).toBe(false)
  expect(sameValue(null, {})).toBe(false)
})

test('counts what differs from the saved values; typing a value back is no change', () => {
  const { result } = form()
  expect(result.current).toMatchObject({ count: 0, dirty: false, status: 'idle', consequence: '' })
  act(() => { result.current.set('zone', 'Europe/Berlin'); result.current.set('hosts', ['a', 'b']) })
  expect(result.current.count).toBe(2)
  expect(result.current.values).toEqual({ zone: 'Europe/Berlin', hosts: ['a', 'b'], port: 80 })
  act(() => result.current.set('hosts', ['a']))
  expect(result.current.count).toBe(1)
  act(() => result.current.discard())
  expect(result.current.values).toEqual(SAVED)
})

test('a row carries the changed marker and, where a default is known, the way back to it', () => {
  const { result } = form()
  expect(result.current.row('zone')).toEqual({ changed: false, error: undefined, isDefault: undefined, onReset: undefined })
  expect(result.current.row('port').isDefault).toBe(false)
  act(() => result.current.row('port').onReset?.())
  expect(result.current.values.port).toBe(443)
  expect(result.current.row('port')).toMatchObject({ changed: true, isDefault: true })
  expect(result.current.consequence).toBe('Restarts Traefik.')
  act(() => { result.current.reset('zone'); result.current.set('port', 81); result.current.reset('port') })
  expect(result.current.values).toMatchObject({ zone: 'UTC', port: 443 })
})

test('saves only the sections with edits, in order, and tells the page', async () => {
  const onSaved = vi.fn()
  const { result, rerender } = form({ onSaved })
  act(() => { result.current.set('port', 8080); result.current.set('zone', 'Asia/Tokyo') })
  let ok: boolean | undefined
  await act(async () => { ok = await result.current.save() })
  expect(ok).toBe(true)
  expect(save.basics.mock.invocationCallOrder[0]).toBeLessThan(save.net.mock.invocationCallOrder[0])
  expect(save.net).toHaveBeenCalledWith({ zone: 'Asia/Tokyo', hosts: ['a'], port: 8080 }, ['port'])
  expect(onSaved).toHaveBeenCalledWith(['Basics', 'Network'])
  // before the page's data has caught up the saved value stays on screen, and is no edit any more
  expect(result.current).toMatchObject({ dirty: false, status: 'saved', message: 'Saved.' })
  expect(result.current.values.port).toBe(8080)
  // a later answer of the server wins again
  rerender({ saved: { ...SAVED, zone: 'Asia/Tokyo', port: 8081 } })
  expect(result.current.values.port).toBe(8081)
  expect(await result.current.save()).toBe(false) // nothing to save, no call
  expect(save.net).toHaveBeenCalledTimes(1)
  act(() => result.current.set('port', 1))
  expect(result.current.status).toBe('idle')
})

test('what the server made of the value replaces what was sent', async () => {
  save.net.mockResolvedValue({ hosts: ['a', 'b.example.com'] })
  const { result } = form()
  act(() => result.current.set('hosts', ['a', 'B.example.com']))
  await act(async () => { await result.current.save() })
  expect(result.current.values.hosts).toEqual(['a', 'b.example.com'])
})

test('a failure stops the run, keeps the edits, names both sides and shows the field', async () => {
  const onSaved = vi.fn()
  const extra: SettingsSection<V & { last: string }>[] = [
    { id: 'basics', label: 'Basics', keys: ['zone'], save: save.basics },
    { id: 'net', label: 'Network', keys: ['hosts', 'port'], save: save.net },
    { id: 'end', label: 'Rest', keys: ['last'], save: vi.fn() },
  ]
  document.body.innerHTML = '<details><section id="net"><input id="other"><input aria-invalid="true" id="port"></section></details>'
  save.net.mockRejectedValue(new ApiError(422, 'validation', 'Check the values', { errors: [{ loc: ['body', 'port'], msg: 'Port is taken' }] }))
  const saved = { ...SAVED, last: '' } // one object: a new one on every render would mean a new answer every time
  const { result } = renderHook(() => useSettingsForm({ saved, sections: extra, onSaved }))
  act(() => { result.current.set('zone', 'Asia/Tokyo'); result.current.set('port', 81); result.current.set('last', 'x') })
  let ok: boolean | undefined
  await act(async () => { ok = await result.current.save() })
  expect(ok).toBe(false)
  expect(result.current).toMatchObject({ status: 'failed', count: 2, failed: 'net' })
  expect(result.current.message).toBe('Saved Basics. Could not save Network: Check the values. Not tried: Rest.')
  expect(extra[2].save).not.toHaveBeenCalled()
  expect(onSaved).toHaveBeenCalledWith(['Basics'])
  expect(result.current.section('net')).toEqual({ id: 'net', error: 'Check the values' })
  expect(result.current.section('basics').error).toBeUndefined()
  expect(result.current.row('port').error).toBe('Port is taken')
  // the reader is taken there
  expect(document.querySelector('details')).toHaveAttribute('open')
  expect(document.getElementById('port')).toHaveFocus()
  // editing the field takes its message away and leaves the focus where the reader is; discarding takes everything away
  document.getElementById('other')!.focus()
  act(() => result.current.set('port', 82))
  expect(result.current.row('port').error).toBeUndefined()
  expect(document.getElementById('other')).toHaveFocus()
  // a second refusal of the same section takes the reader there again
  await act(async () => { await result.current.save() })
  expect(document.getElementById('port')).toHaveFocus()
  act(() => result.current.discard())
  expect(result.current).toMatchObject({ status: 'idle', message: '', failed: null })
  document.body.innerHTML = ''
})

test('a bad value stops the save before any call, but only in a section with edits', async () => {
  const validate = (v: V) => ({ ...(v.zone ? {} : { zone: 'Enter a time zone.' }), ...(v.port > 99 ? { port: 'Too high.' } : {}) })
  const { result } = form({ validate })
  act(() => result.current.set('port', 100))
  await act(async () => { await result.current.save() })
  expect(result.current).toMatchObject({ status: 'invalid', failed: 'net', message: "Check Network: a value there can't be saved." })
  expect(result.current.row('port').error).toBe('Too high.')
  expect(save.net).not.toHaveBeenCalled()
})

test('edits made while a save runs are kept, and a second press does nothing', async () => {
  let finish = () => {}
  save.basics.mockReturnValue(new Promise<void>((r) => { finish = r }))
  const { result } = form()
  act(() => result.current.set('zone', 'Asia/Tokyo'))
  let first: Promise<boolean> | undefined
  act(() => { first = result.current.save() })
  expect(result.current.status).toBe('saving')
  expect(await result.current.save()).toBe(false)
  act(() => result.current.set('zone', 'Asia/Seoul'))
  await act(async () => { finish(); await first })
  expect(save.basics).toHaveBeenCalledTimes(1)
  expect(result.current).toMatchObject({ dirty: true, count: 1 })
  expect(result.current.values.zone).toBe('Asia/Seoul')
})

test('the first reload after a save wins, also when the server put the old value back', async () => {
  const { result, rerender } = form()
  act(() => result.current.set('zone', 'utc '))
  await act(async () => { await result.current.save() })
  expect(result.current.values.zone).toBe('utc ')
  rerender({ saved: { ...SAVED } }) // stored as "UTC", which is what the page had before
  expect(result.current.values.zone).toBe('UTC')
  act(() => result.current.set('port', 81))
  await act(async () => { await result.current.save() })
  expect(save.net).toHaveBeenCalledWith({ ...SAVED, port: 81 }, ['port'])
})

test('a write-only value is gone once it is saved, and stays while it is not', async () => {
  type S = { user: string; token: string }
  const store = vi.fn<(v: S, changed: string[]) => Promise<void>>().mockRejectedValueOnce(new Error('x')).mockResolvedValue(undefined)
  const secret: SettingsSection<S>[] = [{ id: 's', label: 'Sign-in', keys: ['user', 'token'], writeOnly: ['token'], save: store }]
  const saved: S = { user: 'a', token: '' }
  const { result } = renderHook(() => useSettingsForm<S>({ saved, sections: secret }))
  act(() => result.current.set('token', 'example-token'))
  await act(async () => { await result.current.save() })
  expect(result.current.values.token).toBe('example-token') // refused: nothing to type again
  await act(async () => { await result.current.save() })
  expect(result.current.values.token).toBe('')
  act(() => result.current.set('user', 'b'))
  await act(async () => { await result.current.save() })
  expect(store).toHaveBeenLastCalledWith({ user: 'b', token: '' }, ['user'])
})

test('an edit that was undone by hand does not come back when somebody else changes the setting', () => {
  const { result, rerender } = form()
  act(() => result.current.set('zone', 'Asia/Tokyo'))
  act(() => result.current.set('zone', 'UTC'))
  rerender({ saved: { ...SAVED, zone: 'Europe/Berlin' } })
  expect(result.current).toMatchObject({ count: 0, values: { zone: 'Europe/Berlin' } })
})

test('a value put back while the save runs is a new edit once that save is through', async () => {
  let finish = () => {}
  save.basics.mockReturnValue(new Promise<void>((r) => { finish = r }))
  const { result } = form()
  act(() => result.current.set('zone', 'Asia/Tokyo'))
  let run: Promise<boolean> | undefined
  act(() => { run = result.current.save() })
  act(() => result.current.set('zone', 'UTC'))
  await act(async () => { finish(); await run })
  expect(result.current).toMatchObject({ count: 1, values: { zone: 'UTC' } })
})

test('undoing the refused edit by hand takes the failure away for good', async () => {
  save.basics.mockRejectedValue(new ApiError(409, 'conflict', 'Not now.'))
  const { result } = form()
  act(() => result.current.set('zone', 'Asia/Tokyo'))
  await act(async () => { await result.current.save() })
  expect(result.current.section('basics').error).toBe('Not now.')
  act(() => result.current.set('zone', 'UTC'))
  expect(result.current).toMatchObject({ status: 'idle', message: '', failed: null })
  act(() => result.current.set('zone', 'Asia/Seoul'))
  expect(result.current.section('basics').error).toBeUndefined()
  expect(result.current.status).toBe('idle')
})

test('saved values built on every render do not loop', async () => {
  const { result } = renderHook(() => useSettingsForm<V>({ sections, saved: { ...SAVED, hosts: ['a'] } }))
  act(() => result.current.set('port', 81))
  expect(result.current).toMatchObject({ count: 1, values: { port: 81 } })
  await act(async () => { await result.current.save() })
  expect(result.current).toMatchObject({ count: 0, status: 'saved' })
})

test('the edit of a field that is hidden is kept, but not counted, checked or sent until it shows again', async () => {
  const { result } = form({
    hidden: (v) => (v.zone === 'UTC' ? [] : ['port']),
    validate: (v) => (v.port > 65535 ? { port: 'Too high.' } : {}),
  })
  act(() => { result.current.set('hosts', ['b']); result.current.set('port', 70000) })
  expect(result.current).toMatchObject({ count: 2, consequence: 'Restarts Traefik.' })
  act(() => result.current.set('zone', 'Europe/Berlin'))
  expect(result.current).toMatchObject({ count: 2, consequence: '', values: { port: 70000 } })
  await act(async () => { expect(await result.current.save()).toBe(true) })
  expect(save.net).toHaveBeenCalledWith(expect.anything(), ['hosts'])
  expect(result.current).toMatchObject({ count: 0, dirty: false, unsaved: 1 })
  act(() => result.current.set('zone', 'UTC'))
  expect(result.current).toMatchObject({ count: 2, values: { port: 70000 } })
  await act(async () => { expect(await result.current.save()).toBe(false) })
  expect(result.current.row('port').error).toBe('Too high.')
  act(() => result.current.discard())
  expect(result.current.values.port).toBe(80)
})
