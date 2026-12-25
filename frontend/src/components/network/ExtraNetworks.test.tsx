/* extra networks: the list's empty state, a preview that only reads (apply=false), and the preview's
   findings carrying their tone and hint. */
import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import type { Schemas } from '../../api/client'
import { held, res, sent, sentCount, stubFetch } from '../../test/helpers'
import { ExtraNetworks } from './ExtraNetworks'

const extra = (over: Record<string, unknown> = {}) => ({
  name: 'media', driver: 'bridge', ipvlan_mode: 'l2', parent: 'eth1', v4_subnet: '192.168.50.0/24', v6_subnet: null,
  attached_apps: ['sonarr'], warnings: [], v4_gateway: null, v4_ip_range: null, v6_gateway: null, v6_ip_range: null,
  ...over,
} as unknown as Schemas['ExtraOut'])
const preview = (over: Record<string, unknown> = {}) => ({
  lines: ['network create media', 'attach sonarr'], findings: [
    { code: 'gateway', path: 'v4_gateway', status: 'warn', message: 'no gateway', hint: 'set one' },
  ],
  ...over,
} as unknown as Schemas['ExtraPreview'])

afterEach(() => vi.unstubAllGlobals())

test('the empty list is in words, with a blank create form disabled until named', async () => {
  stubFetch({ 'GET /api/network/extra': res({ extras: [] }) })
  render(<ExtraNetworks />)
  expect(await screen.findByText('No extra networks')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'New network' }))
  expect(screen.getByRole('button', { name: 'Preview' })).toBeDisabled()
})

test('a named network previews with apply=false, and the finding says its hint', async () => {
  const f = stubFetch({
    'GET /api/network/extra': res({ extras: [] }),
    'POST /api/network/extra': res(preview()),
  })
  render(<ExtraNetworks />)
  fireEvent.click(await screen.findByRole('button', { name: 'New network' }))
  fireEvent.change(screen.getByLabelText('Extra network name'), { target: { value: 'media' } })
  fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
  const box = await screen.findByLabelText('Change preview')
  expect(box).toHaveTextContent('network create media')
  expect(box).toHaveTextContent('warn: no gateway (set one)')
  const body = JSON.parse(String(sent(f, 'POST /api/network/extra')?.body))
  expect(body.apply).toBe(false)
  expect(body.network).toMatchObject({ name: 'media', driver: 'bridge', ipvlan_mode: 'l2', parent: null })
})

test('the list shows where a network lives and who uses it; Edit locks the name and sends PUT', async () => {
  const f = stubFetch({
    'GET /api/network/extra': res({ extras: [extra()] }),
    'PUT /api/network/extra/media': res(preview()),
  })
  render(<ExtraNetworks />)
  expect(await screen.findByText('eth1, 192.168.50.0/24 · used by sonarr')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Edit media' }))
  expect(screen.getByRole('dialog', { name: 'Change media' })).toBeInTheDocument()
  const name = screen.getByLabelText('Extra network name')
  expect(name).toBeDisabled()
  fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
  await vi.waitFor(() => expect(sent(f, 'PUT /api/network/extra/media')).toBeDefined())
})

test('a failed preview is an alert', async () => {
  stubFetch({
    'GET /api/network/extra': res({ extras: [] }),
    'POST /api/network/extra': res({ code: 'validation', message: 'subnet overlaps' }, 422),
  })
  render(<ExtraNetworks />)
  fireEvent.click(await screen.findByRole('button', { name: 'New network' }))
  fireEvent.change(screen.getByLabelText('Extra network name'), { target: { value: 'media' } })
  fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('subnet overlaps')
})

test('only macvlan and ipvlan ask for a parent interface; a value typed for one is not sent for a bridge', async () => {
  const f = stubFetch({ 'GET /api/network/extra': res({ extras: [] }), 'POST /api/network/extra': res(preview()) })
  render(<ExtraNetworks />)
  fireEvent.click(await screen.findByRole('button', { name: 'New network' }))
  expect(screen.queryByLabelText('Parent interface')).toBeNull()
  fireEvent.change(screen.getByLabelText('Extra network name'), { target: { value: 'media' } })
  fireEvent.change(screen.getByLabelText('Driver'), { target: { value: 'ipvlan' } })
  fireEvent.change(screen.getByLabelText('IPvlan mode'), { target: { value: 'l3' } })
  fireEvent.change(screen.getByLabelText('Parent interface'), { target: { value: 'eth1' } })
  fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
  await screen.findByLabelText('Change preview')
  expect(JSON.parse(String(sent(f, 'POST /api/network/extra')?.body)).network).toMatchObject({ driver: 'ipvlan', ipvlan_mode: 'l3', parent: 'eth1' })
  // an edit after the preview drops it: Apply only ever sends what was previewed
  fireEvent.change(screen.getByLabelText('Driver'), { target: { value: 'bridge' } })
  expect(screen.queryByRole('button', { name: 'Apply' })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
  await screen.findByLabelText('Change preview')
  const last = f.mock.calls.filter((c) => c[1]?.method === 'POST').at(-1)
  expect(JSON.parse(String(last?.[1]?.body)).network).toMatchObject({ driver: 'bridge', ipvlan_mode: 'l2', parent: null })
})

test('the choice to detach works the removal preview out again before anything can be applied', async () => {
  const f = stubFetch({
    'GET /api/network/extra': res({ extras: [extra()] }),
    'DELETE /api/network/extra/media?detach=false&apply=false': res({ code: 'conflict', message: 'apps are attached: sonarr' }, 409),
    'DELETE /api/network/extra/media?detach=true&apply=false': res(preview({ lines: ['detach sonarr', 'network rm media'] })),
    'DELETE /api/network/extra/media?detach=true&apply=true': res(preview({ job_id: null })),
  })
  render(<ExtraNetworks />)
  fireEvent.click(await screen.findByRole('button', { name: 'Delete media' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('apps are attached: sonarr')
  expect(screen.getByRole('button', { name: 'Apply' })).toBeDisabled()
  fireEvent.click(screen.getByLabelText('Detach attached apps when deleting'))
  expect(await screen.findByLabelText('Change preview')).toHaveTextContent('detach sonarr')
  fireEvent.click(screen.getByRole('button', { name: 'Apply' }))
  await vi.waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(f.mock.calls.filter((c) => String(c[0]).includes('apply=true'))).toHaveLength(1)
})

test('an answer for the other choice, on screen or still on its way, does not count for the new one', async () => {
  const refusal = res({ code: 'conflict', message: 'apps are attached: sonarr' }, 409)
  const [first, second] = [held(refusal), held(res(preview({ lines: ['detach sonarr'] })))]
  const f = stubFetch({
    'GET /api/network/extra': res({ extras: [extra()] }),
    'DELETE /api/network/extra/media?detach=false&apply=false': first.route,
    'DELETE /api/network/extra/media?detach=true&apply=false': second.route,
    'DELETE /api/network/extra/media?detach=true&apply=true': res({ code: 'conflict', message: 'a job is running' }, 409),
  })
  render(<ExtraNetworks />)
  fireEvent.click(await screen.findByRole('button', { name: 'Delete media' }))
  const detach = screen.getByLabelText('Detach attached apps when deleting')
  await vi.waitFor(() => expect(sentCount(f, 'DELETE /api/network/extra/media?detach=false&apply=false')).toBe(1))
  fireEvent.click(detach)
  await first.answer() // too late: the choice is another one now
  expect(screen.queryByRole('alert')).toBeNull()
  await vi.waitFor(() => expect(sentCount(f, 'DELETE /api/network/extra/media?detach=true&apply=false')).toBe(1))
  await second.answer()
  expect(screen.getByLabelText('Change preview')).toHaveTextContent('detach sonarr')
  fireEvent.click(screen.getByRole('button', { name: 'Apply' }))
  expect(detach).toBeDisabled() // while it is being applied
  expect(await screen.findByRole('alert')).toHaveTextContent('a job is running')
  expect(detach).toBeEnabled()
  fireEvent.click(detach)
  expect(screen.queryByRole('alert')).toBeNull() // the refusal was for the other choice
  await vi.waitFor(() => expect(sentCount(f, 'DELETE /api/network/extra/media?detach=false&apply=false')).toBe(2))
  await first.answer()
  expect(screen.getByRole('alert')).toHaveTextContent('apps are attached: sonarr')
  expect(screen.getByRole('button', { name: 'Apply' })).toBeDisabled()
})

test('a running preview can be left, a change that is being applied can not', async () => {
  const [look, apply] = [held(res(preview())), held(res(preview({ job_id: null })))]
  const f = stubFetch({ 'GET /api/network/extra': res({ extras: [extra()] }),
    'DELETE /api/network/extra/media?detach=false&apply=false': look.route,
    'DELETE /api/network/extra/media?detach=false&apply=true': apply.route })
  render(<ExtraNetworks />)
  fireEvent.click(await screen.findByRole('button', { name: 'Delete media' }))
  expect(screen.getByRole('button', { name: 'Cancel' })).toBeEnabled()
  await vi.waitFor(() => expect(sentCount(f, 'DELETE /api/network/extra/media?detach=false&apply=false')).toBe(1))
  await look.answer()
  fireEvent.click(screen.getByRole('button', { name: 'Apply' }))
  expect(screen.getByRole('button', { name: 'Cancel' })).toBeDisabled()
  await vi.waitFor(() => expect(sentCount(f, 'DELETE /api/network/extra/media?detach=false&apply=true')).toBe(1))
  await apply.answer()
  await vi.waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
})

const posts = (f: ReturnType<typeof stubFetch>) =>
  f.mock.calls.filter((c) => c[1]?.method === 'POST').map((c) => JSON.parse(String(c[1]?.body)) as { network: Record<string, unknown>; apply: boolean })

test('an answer that comes after an edit is dropped; Apply sends exactly the network that was previewed', async () => {
  const look = held(res(preview()))
  const f = stubFetch({ 'GET /api/network/extra': res({ extras: [] }), 'POST /api/network/extra': look.route })
  render(<ExtraNetworks />)
  fireEvent.click(await screen.findByRole('button', { name: 'New network' }))
  const name = screen.getByLabelText('Extra network name')
  fireEvent.change(name, { target: { value: 'media' } })
  fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
  await vi.waitFor(() => expect(posts(f)).toHaveLength(1))
  fireEvent.change(name, { target: { value: 'games' } })
  await look.answer()
  expect(screen.queryByLabelText('Change preview')).toBeNull()
  expect(screen.queryByRole('button', { name: 'Apply' })).toBeNull()

  fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
  await vi.waitFor(() => expect(posts(f)).toHaveLength(2))
  await look.answer()
  fireEvent.click(screen.getByRole('button', { name: 'Apply' }))
  await vi.waitFor(() => expect(posts(f)).toHaveLength(3))
  expect(posts(f)[2]).toEqual({ network: posts(f)[1].network, apply: true })
  expect(posts(f)[2].network.name).toBe('games')
  // nothing can be edited or left while the change is made
  expect(name).toBeDisabled()
  expect(screen.getByRole('button', { name: 'Cancel' })).toBeDisabled()
  await look.answer(res({ code: 'conflict', message: 'the subnet is taken' }, 409))
  expect(screen.getByRole('alert')).toHaveTextContent('the subnet is taken')
  expect(name).toBeEnabled()
})

test('a refusal that comes after an edit is dropped too', async () => {
  const look = held()
  const f = stubFetch({ 'GET /api/network/extra': res({ extras: [] }), 'POST /api/network/extra': look.route })
  render(<ExtraNetworks />)
  fireEvent.click(await screen.findByRole('button', { name: 'New network' }))
  fireEvent.change(screen.getByLabelText('Extra network name'), { target: { value: 'media' } })
  fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
  await vi.waitFor(() => expect(posts(f)).toHaveLength(1))
  fireEvent.change(screen.getByLabelText('Extra network name'), { target: { value: 'games' } })
  await look.answer(res({ code: 'conflict', message: 'media is taken' }, 409))
  expect(screen.queryByRole('alert')).toBeNull()
})
