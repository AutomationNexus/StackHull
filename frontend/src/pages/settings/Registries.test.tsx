import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { held, res, sent, sentCount, stubFetch } from '../../test/helpers'
import { renderAt } from '../../test/render'
import { Registries } from './Registries'

beforeEach(() => { document.cookie = 'hull_csrf=tok' })
afterEach(() => vi.unstubAllGlobals())

const open = () => renderAt(<Registries />, '/settings/registries')
const body = (f: ReturnType<typeof stubFetch>, key: string) => JSON.parse(sent(f, key)!.body as string)
const bad = (field: string, msg: string) =>
  res({ code: 'validation_error', message: 'invalid', detail: { errors: [{ loc: [field], msg, type: 'value_error' }] } }, 422)

test('entries show the host and username but never a password', async () => {
  stubFetch({ 'GET /api/registries': res([{ host: 'ghcr.io', username: 'bob', password_set: true }, { host: 'r.example.com', username: 'amy', password_set: false }]) })
  open()
  expect(await screen.findByText('ghcr.io')).toBeInTheDocument()
  expect(document.body).toHaveTextContent('bob, password saved')
  expect(document.body).toHaveTextContent('amy, password not set')
})

test('adding sends the host, username and password; the password is gone from the page after', async () => {
  const f = stubFetch({
    'GET /api/registries': res([]),
    'PUT /api/registries/ghcr.io': res({ host: 'ghcr.io', username: 'bob', password_set: true }),
  })
  open()
  await userEvent.click(await screen.findByRole('button', { name: 'Add registry' }))
  await userEvent.type(screen.getByLabelText('Registry host'), 'ghcr.io')
  await userEvent.type(screen.getByLabelText('Username'), 'bob')
  await userEvent.type(screen.getByLabelText('Password'), 'S3CRET-PW')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(body(f, 'PUT /api/registries/ghcr.io')).toEqual({ username: 'bob', password: 'S3CRET-PW' })
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  expect(document.body).not.toHaveTextContent('S3CRET-PW')
})

test('editing keeps the stored password: an empty password is sent as null and the host is fixed', async () => {
  const f = stubFetch({
    'GET /api/registries': res([{ host: 'ghcr.io', username: 'bob', password_set: true }]),
    'PUT /api/registries/ghcr.io': res({ host: 'ghcr.io', username: 'rob', password_set: true }),
  })
  open()
  await userEvent.click(await screen.findByRole('button', { name: 'Edit ghcr.io' }))
  expect(screen.getByLabelText('Registry host')).toBeDisabled()
  const user = screen.getByLabelText('Username')
  await userEvent.clear(user)
  await userEvent.type(user, 'rob')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(body(f, 'PUT /api/registries/ghcr.io')).toEqual({ username: 'rob', password: null })
})

test('deleting asks first and then calls DELETE with the encoded host', async () => {
  let rows = [{ host: 'localhost:5000', username: 'bob', password_set: true }]
  const f = stubFetch({
    'GET /api/registries': () => res(rows),
    'DELETE /api/registries/localhost%3A5000': () => { rows = []; return res(null, 204) },
  })
  open()
  await userEvent.click(await screen.findByRole('button', { name: 'Delete localhost:5000' }))
  expect(sent(f, 'DELETE /api/registries/localhost%3A5000')).toBeUndefined()
  expect(screen.getByRole('dialog', { name: 'Delete localhost:5000?' })).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Delete login' }))
  expect(await screen.findByText('No registry logins yet.')).toBeInTheDocument()
})

test('a host 422 lands on the host field and a username 422 on the username field', async () => {
  let n = 0
  stubFetch({
    'GET /api/registries': res([]),
    'PUT /api/registries/nope': () => (++n === 1 ? bad('host', 'not a registry host') : bad('username', 'username is empty')),
  })
  open()
  await userEvent.click(await screen.findByRole('button', { name: 'Add registry' }))
  await userEvent.type(screen.getByLabelText('Registry host'), 'nope')
  await userEvent.type(screen.getByLabelText('Username'), 'x')
  await userEvent.type(screen.getByLabelText('Password'), 'pw')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByText('not a registry host')).toBeInTheDocument()
  await userEvent.type(screen.getByLabelText('Password'), 'pw')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByText('username is empty')).toBeInTheDocument()
  expect(screen.queryByText('not a registry host')).not.toBeInTheDocument()
})

test('no password is prefilled when editing; a stored one shows only as saved', async () => {
  stubFetch({ 'GET /api/registries': res([{ host: 'ghcr.io', username: 'bob', password_set: true }]) })
  open()
  await userEvent.click(await screen.findByRole('button', { name: 'Edit ghcr.io' }))
  const pw = screen.getByLabelText('Password (leave empty to keep)')
  expect(pw).toHaveAttribute('type', 'password')
  expect(pw).toHaveValue('')
  expect(pw).not.toBeRequired()
  expect(screen.getByRole('list', { name: 'Registries' })).toHaveTextContent('bob, password saved')
})

// The edit form: its password is optional, so a second submit would not be stopped by the form itself.
test('Save is busy while the request is out, so a double click saves once', async () => {
  const put = held(res({ host: 'ghcr.io', username: 'rob', password_set: true }))
  const f = stubFetch({
    'GET /api/registries': res([{ host: 'ghcr.io', username: 'bob', password_set: true }]),
    'PUT /api/registries/ghcr.io': put.route,
  })
  open()
  await userEvent.click(await screen.findByRole('button', { name: 'Edit ghcr.io' }))
  await userEvent.clear(screen.getByLabelText('Username'))
  await userEvent.type(screen.getByLabelText('Username'), 'rob')
  await userEvent.dblClick(screen.getByRole('button', { name: 'Save' }))
  expect(sentCount(f, 'PUT /api/registries/ghcr.io')).toBe(1)
  expect(screen.getByRole('button', { name: 'Save' })).toHaveAttribute('aria-busy', 'true')
  expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()
  await put.answer()
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
})

test('a refused save without a field stays in the dialog; a refused delete says why', async () => {
  stubFetch({
    'GET /api/registries': res([{ host: 'ghcr.io', username: 'bob', password_set: true }]),
    'PUT /api/registries/ghcr.io': res({ code: 'conflict', message: 'Docker login failed' }, 409),
    'DELETE /api/registries/ghcr.io': res({ code: 'conflict', message: 'still in use' }, 409),
  })
  open()
  await userEvent.click(await screen.findByRole('button', { name: 'Edit ghcr.io' }))
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByText(/Docker login failed/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
  await userEvent.click(screen.getByRole('button', { name: 'Delete ghcr.io' }))
  await userEvent.click(screen.getByRole('button', { name: 'Delete login' }))
  expect(await screen.findByText(/still in use/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Keep' }))
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
})
