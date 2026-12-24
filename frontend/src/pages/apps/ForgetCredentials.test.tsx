import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type { Schemas } from '../../api/client'
import { res, sent, stubFetch } from '../../test/helpers'
import { ForgetCredentials } from './ForgetCredentials'

const PATH = '/api/apps/whoami/credentials/forget'
const APP = { id: 'whoami', name: 'Whoami', installed: false } as Schemas['AppDetail']
const show = () => render(<ForgetCredentials app={APP} />)

beforeEach(() => { document.cookie = 'hull_csrf=tok' })
afterEach(() => vi.unstubAllGlobals())

test('nothing shows when nothing is kept', async () => {
  const f = stubFetch({ [`GET ${PATH}`]: res({ app: 'whoami', names: [] }) })
  show()
  await waitFor(() => expect(f).toHaveBeenCalled())
  expect(screen.queryByRole('heading')).toBeNull()
})

test('it names what goes, sends just those names and says how many went', async () => {
  let names = ['whoami_db_password', 'whoami_token']
  const f = stubFetch({
    [`GET ${PATH}`]: () => res({ app: 'whoami', names }),
    [`POST ${PATH}`]: () => { names = []; return res({ app: 'whoami', removed: ['whoami_token'], skipped: 1 }) },
  })
  show()
  expect(await screen.findByRole('list', { name: 'Kept credentials' })).toHaveTextContent('whoami_db_password')
  await userEvent.click(screen.getByRole('button', { name: 'Forget credentials' }))
  expect(screen.getByRole('dialog', { name: 'Forget the credentials of Whoami?' })).toHaveTextContent('This deletes 2 stored credentials and cannot be undone.')
  expect(sent(f, `POST ${PATH}`)).toBeUndefined()
  await userEvent.click(screen.getByRole('button', { name: 'Forget them' }))
  expect(await screen.findByText('Deleted 1 stored credential. 1 no longer existed.')).toHaveAttribute('role', 'status')
  expect(JSON.parse(sent(f, `POST ${PATH}`)!.body as string)).toEqual({ names: ['whoami_db_password', 'whoami_token'] })
  await waitFor(() => expect(screen.queryByRole('list', { name: 'Kept credentials' })).toBeNull())
})

test('"Keep" sends nothing, and a refusal stays in the dialog', async () => {
  const f = stubFetch({ [`GET ${PATH}`]: res({ app: 'whoami', names: ['whoami_token'] }), [`POST ${PATH}`]: res({ code: 'conflict', message: 'the app is being installed' }, 409) })
  show()
  await userEvent.click(await screen.findByRole('button', { name: 'Forget credentials' }))
  await userEvent.click(screen.getByRole('button', { name: 'Keep' }))
  expect(sent(f, `POST ${PATH}`)).toBeUndefined()
  await userEvent.click(screen.getByRole('button', { name: 'Forget credentials' }))
  await userEvent.click(screen.getByRole('button', { name: 'Forget them' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('the app is being installed')
  expect(screen.getByRole('dialog')).toBeVisible()
})

test('credentials another app still uses are not offered, with the reason', async () => {
  stubFetch({ [`GET ${PATH}`]: res({ code: 'conflict', message: 'a restore is waiting' }, 409) })
  show()
  expect(await screen.findByText('They cannot be deleted now: a restore is waiting')).toHaveAttribute('role', 'note')
  expect(screen.queryByRole('button')).toBeNull()
})

test('a failed read is an error', async () => {
  stubFetch({ [`GET ${PATH}`]: res({ code: 'internal', message: 'it broke' }, 500) })
  show()
  expect(await screen.findByRole('alert')).toHaveTextContent('it broke')
})
