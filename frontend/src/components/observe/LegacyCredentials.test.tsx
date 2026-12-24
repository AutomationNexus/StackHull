import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, test, vi } from 'vitest'
import { res, sent, sentCount, stubFetch } from '../../test/helpers'
import { renderAt } from '../../test/render'
import { LegacyCredentials } from './LegacyCredentials'

afterEach(() => vi.unstubAllGlobals())
const LIST = 'GET /api/observe/legacy'
const PURGE = 'POST /api/observe/legacy/purge'

test('nothing is shown when no old credential is left', async () => {
  const f = stubFetch({ [LIST]: res({ names: [] }) })
  renderAt(<LegacyCredentials />, '/')
  await waitFor(() => expect(sentCount(f, LIST)).toBe(1))
  expect(screen.queryByRole('heading')).not.toBeInTheDocument()
})

test('deleting asks first, names what it deletes and says how many went', async () => {
  let calls = 0
  const f = stubFetch({
    [LIST]: (() => res({ names: ++calls === 1 ? ['old_a', 'old_b'] : [] })) as never,
    [PURGE]: res({ removed: ['old_a', 'old_b'], skipped: [] }),
  })
  renderAt(<LegacyCredentials />, '/')
  expect(await screen.findByText('old_a')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Delete old credentials' }))
  const dialog = screen.getByRole('dialog')
  expect(dialog).toHaveTextContent('This cannot be undone')
  expect(sent(f, PURGE)).toBeUndefined()
  await userEvent.click(within(dialog).getByRole('button', { name: 'Delete them' }))
  expect(await screen.findByText('Deleted 2 old credentials.')).toBeInTheDocument()
  expect(JSON.parse(sent(f, PURGE)?.body as string)).toEqual({ names: ['old_a', 'old_b'] })
  await waitFor(() => expect(screen.queryByText('old_a')).not.toBeInTheDocument())
})

test('a refused delete keeps the question open with the reason', async () => {
  stubFetch({ [LIST]: res({ names: ['old_a'] }), [PURGE]: res({ code: 'internal', message: 'disk full' }, 500) })
  renderAt(<LegacyCredentials />, '/')
  await userEvent.click(await screen.findByRole('button', { name: 'Delete old credentials' }))
  await userEvent.click(screen.getByRole('button', { name: 'Delete them' }))
  expect(await within(screen.getByRole('dialog')).findByText(/disk full/)).toBeInTheDocument()
})

test('a list that cannot be read says so', async () => {
  stubFetch({ [LIST]: res({ code: 'internal', message: 'boom' }, 500) })
  renderAt(<LegacyCredentials />, '/')
  expect(await screen.findByRole('alert')).toHaveTextContent('boom')
})
