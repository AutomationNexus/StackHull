import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { res, sent, stubEventSource, stubFetch } from '../../test/helpers'
import { MAP_URL, mapDoc, partialDoc, SEGMENT_URL } from '../../test/networkMap'
import { renderAt } from '../../test/render'
import { NetworkMap } from './NetworkMap'
import type { MapSegmentation } from './model'
import { SegmentationCard } from './SegmentationCard'

beforeEach(() => { document.cookie = 'hull_csrf=tok' })
afterEach(() => vi.unstubAllGlobals())

const card = (seg: MapSegmentation, onReload = vi.fn()) => renderAt(<SegmentationCard seg={seg} onReload={onReload} />, '/network/map')
const failed = (n: number): MapSegmentation => ({
  phase: 'partial', job_active: false,
  apps: Array.from({ length: n }, (_, i) => ({ app_id: `app${i + 1}`, status: 'failed', attempts: i + 1, last_error: `boom ${i + 1}` })),
})

// Test 2
test('a failed app shows its link, the word failed, its attempts and its error', () => {
  card(partialDoc().segmentation)
  expect(screen.getByRole('region', { name: 'Network segmentation' })).toBeInTheDocument()
  expect(screen.getByText('partial')).toBeInTheDocument()
  expect(screen.getByText('1 segmented, 1 failed')).toBeInTheDocument()
  const list = screen.getByRole('list', { name: 'Apps that did not move' })
  expect(within(list).getByRole('link', { name: 'sonarr' })).toHaveAttribute('href', '/apps/sonarr')
  expect(within(list).getByText('failed')).toBeInTheDocument()
  expect(within(list).getByText('2 attempts')).toBeInTheDocument()
  expect(within(list).getByText('example: network not found')).toBeInTheDocument()
})

test('a last_error is text, never an element', () => {
  const seg = { ...failed(1), apps: [{ app_id: 'x', status: 'failed', attempts: 1, last_error: '<img src=x onerror=alert(1)>' }] }
  card(seg)
  const list = screen.getByRole('list', { name: 'Apps that did not move' })
  expect(within(list).getByText('<img src=x onerror=alert(1)>')).toBeInTheDocument()
  expect(list.querySelector('img')).toBeNull()
})

test('an app id is encoded in its link', () => {
  card({ phase: 'partial', job_active: false, apps: [{ app_id: 'a/b c', status: 'failed', attempts: 1 }] })
  expect(screen.getByRole('link', { name: 'a/b c' })).toHaveAttribute('href', '/apps/a%2Fb%20c')
})

test('more than ten apps list ten and say how many more', () => {
  card(failed(13))
  const list = screen.getByRole('list', { name: 'Apps that did not move' })
  expect(within(list).getAllByRole('link')).toHaveLength(10)
  expect(within(list).getByText('and 3 more')).toBeInTheDocument()
})

test('a healthy host has no list and says every app is on its stack network', () => {
  card(mapDoc().segmentation)
  expect(screen.queryByRole('list')).toBeNull()
  expect(screen.getByText('Every app is on its stack network.')).toBeInTheDocument()
  expect(screen.queryByRole('button')).toBeNull()
})

test('the button is shown disabled with its reason while a migration job is active', () => {
  card({ ...partialDoc().segmentation, job_active: true })
  expect(screen.getByRole('button', { name: 'Retry' })).toBeDisabled()
  expect(screen.getByText('A network migration is already queued or running.')).toBeInTheDocument()
})

test('before the first run there is text and no button', () => {
  card({ phase: 'pending', job_active: false, apps: [] })
  expect(screen.queryByRole('button')).toBeNull()
  expect(screen.getByText(/Not started\. It starts by itself/)).toBeInTheDocument()
})

// Test 3
test('Cancel closes the dialog and sends nothing; Escape too', async () => {
  const f = stubFetch({ [SEGMENT_URL]: res({ job_id: 5 }, 202) })
  card(partialDoc().segmentation)
  await userEvent.click(screen.getByRole('button', { name: 'Retry' }))
  const dialog = screen.getByRole('dialog', { name: 'Retry the network migration?' })
  expect(within(dialog).getByText(/for the 1 app that did not move/)).toBeInTheDocument()
  await userEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }))
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(screen.getByRole('button', { name: 'Retry' })).toHaveFocus()

  await userEvent.click(screen.getByRole('button', { name: 'Retry' }))
  screen.getByRole('dialog').dispatchEvent(new Event('cancel', { cancelable: true }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(f.mock.calls.filter((c) => (c[1]?.method ?? 'GET') !== 'GET')).toHaveLength(0)
})

test('Confirm sends one POST {retry:true}, shows the job, and the job ending reads the map again once', async () => {
  const ES = stubEventSource()
  let reads = 0
  const f = stubFetch({
    [MAP_URL]: () => { reads += 1; return res(reads === 1 ? partialDoc() : mapDoc()) },
    [SEGMENT_URL]: res({ job_id: 5 }, 202),
  })
  renderAt(<NetworkMap />, '/network/map')
  await userEvent.click(await screen.findByRole('button', { name: 'Retry' }))
  await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Retry migration' }))

  expect(await screen.findByRole('region', { name: 'Job 5' })).toBeInTheDocument()
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(screen.getByRole('button', { name: 'Retry' })).toBeDisabled() // in flight
  const posts = f.mock.calls.filter((c) => c[1]?.method === 'POST')
  expect(posts).toHaveLength(1)
  expect(JSON.parse(String(sent(f, SEGMENT_URL)?.body))).toEqual({ retry: true })
  expect(reads).toBe(1)

  ES.instances[0].emit({ type: 'status', status: 'succeeded' })
  await waitFor(() => expect(reads).toBe(2))
  // the card changes only with the next read: now healthy, so no button
  await waitFor(() => expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull())
  expect(screen.getByText('Every app is on its stack network.')).toBeInTheDocument()
})

test('a 409 shows the API text with its error id in a warn alert and closes the dialog', async () => {
  stubFetch({
    [SEGMENT_URL]: res({ code: 'conflict', message: 'A rollback is pending', detail: { error_id: 'abc123def456' } }, 409),
  })
  card(partialDoc().segmentation)
  await userEvent.click(screen.getByRole('button', { name: 'Retry' }))
  await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Retry migration' }))
  const alert = await screen.findByText(/A rollback is pending/)
  expect(alert).toHaveTextContent('Error id: abc123def456')
  expect(alert).toHaveAttribute('data-tone', 'warn')
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(screen.queryByRole('region', { name: /^Job/ })).toBeNull()
  expect(screen.getByRole('button', { name: 'Retry' })).toBeEnabled()
})
