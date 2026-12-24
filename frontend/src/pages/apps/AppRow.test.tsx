import { cleanup, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { res, sent, stubFetch } from '../../test/helpers'
import { renderAt } from '../../test/render'
import type { Tile } from '../dashboard/appLink'
import { AppRow } from './AppRow'

beforeEach(() => { document.cookie = 'hull_csrf=tok' })
afterEach(() => { cleanup(); vi.unstubAllGlobals() })

const app = (extra: Partial<Tile> = {}) => ({ id: 'plex', name: 'Plex', group: 'media', installed: true, state: 'running', has_icon: false, ...extra }) as Tile
function setup(a: Tile = app()) {
  const calls = { onFavourite: vi.fn(), onSelect: vi.fn(), onRemove: vi.fn(), onJob: vi.fn(), onError: vi.fn() }
  renderAt(<ul><AppRow app={a} automatic={false} favourite={false} selected={false} {...calls} /></ul>, '/apps')
  return calls
}
const choose = async (name: string) => {
  await userEvent.click(screen.getByRole('button', { name: 'Actions for Plex' }))
  await userEvent.click(screen.getByRole('button', { name }))
}

test('Stop asks first and names what needs the app', async () => {
  const f = stubFetch({
    'GET /api/apps/plex/dependents': res({ app: 'plex', required_by: ['overseerr'], linked_by: [], confirm_required: true }),
    'POST /api/apps/plex/stop?confirm=true': res({ job_id: 9 }, 202),
  })
  const c = setup()
  await choose('Stop Plex')
  const dialog = await screen.findByRole('dialog', { name: 'Stop Plex' })
  expect(dialog).toHaveTextContent('Needed by: overseerr')
  expect(sent(f, 'POST /api/apps/plex/stop?confirm=true')).toBeUndefined()
  await userEvent.click(within(dialog).getByRole('button', { name: 'Stop Plex' }))
  await vi.waitFor(() => expect(c.onJob).toHaveBeenCalledWith(9))
})

test('a stopped app offers Start; a refusal is reported', async () => {
  stubFetch({ 'POST /api/apps/plex/start': res({ code: 'conflict', message: 'a job is running' }, 409) })
  const c = setup(app({ state: 'stopped' }))
  await userEvent.click(screen.getByRole('button', { name: 'Actions for Plex' }))
  expect(screen.queryByRole('button', { name: 'Stop Plex' })).toBeNull()
  await userEvent.click(screen.getByRole('button', { name: 'Start Plex' }))
  await vi.waitFor(() => expect(c.onError).toHaveBeenLastCalledWith('a job is running'))
  expect(c.onJob).not.toHaveBeenCalled()
})

test('select, favourite and remove are handed to the page; a link that is not http is not shown', async () => {
  stubFetch({})
  const c = setup(app({ url: 'javascript:alert(1)' }))
  await userEvent.click(screen.getByRole('checkbox', { name: 'Select Plex' }))
  await userEvent.click(screen.getByRole('button', { name: 'Favourite Plex' }))
  await choose('Remove… Plex')
  expect(c.onSelect).toHaveBeenCalledWith(true)
  expect(c.onFavourite).toHaveBeenCalledOnce()
  expect(c.onRemove).toHaveBeenCalledOnce()
  expect(screen.queryByRole('link', { name: 'Open Plex' })).toBeNull()
})
