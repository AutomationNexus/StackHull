import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { NAV } from '../../nav'
import { res, sent, stubFetch } from '../../test/helpers'
import { renderAt } from '../../test/render'
import { Site } from './Site'

beforeEach(() => {
  document.cookie = 'hull_csrf=tok'
})
afterEach(() => vi.unstubAllGlobals())

const group = (values: Record<string, unknown>, readOnly: string[] = []) => ({
  values, read_only: readOnly,
  read_only_reasons: Object.fromEntries(readOnly.map((k) => [k, 'locked'])),
})
const body = (f: ReturnType<typeof stubFetch>, key: string) => JSON.parse(sent(f, key)?.body as string)

test('the nav has a Site entry', () => {
  expect(NAV).toContainEqual({ path: '/settings/site', label: 'Site', section: 'Settings' })
})

test('an unset identity opens empty and saves only the fields that changed', async () => {
  const f = stubFetch({
    'GET /api/settings/site': res(group({ id: null, name: null })),
    'PUT /api/settings/site': res(group({ id: 'node-b', name: 'Node B' })),
  })
  renderAt(<Site />, '/settings/site')
  const id = await screen.findByLabelText('Site id')
  expect(id).toHaveValue('')
  await userEvent.type(id, 'Node-B')
  await userEvent.type(screen.getByLabelText('Display name'), 'Node B')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  await screen.findByRole('status')
  expect(sent(f, 'PUT /api/settings/site')?.headers['X-CSRF-Token']).toBe('tok')
  expect(body(f, 'PUT /api/settings/site')).toEqual({ id: 'node-b', name: 'Node B' })
})

test('clearing a field sends null, and a field that did not change is left out', async () => {
  const f = stubFetch({
    'GET /api/settings/site': res(group({ id: 'node-b', name: 'Node B' })),
    'PUT /api/settings/site': res(group({ id: 'node-b', name: null })),
  })
  renderAt(<Site />, '/settings/site')
  const name = await screen.findByLabelText('Display name')
  await userEvent.clear(name)
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  await screen.findByRole('status')
  expect(body(f, 'PUT /api/settings/site')).toEqual({ name: null })
})
