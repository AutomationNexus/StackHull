import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type { Schemas } from '../../api/client'
import { res, stubFetch } from '../../test/helpers'
import { Doctor } from './Doctor'

beforeEach(() => {
  document.cookie = 'hull_csrf=tok'
})
afterEach(() => vi.unstubAllGlobals())

const check = (id: string, status: 'ok' | 'info' | 'warn' | 'fail', summary: string, hint: string | null = null, data = {}, link: string | null = null): Schemas['CheckOut'] =>
  ({ id, status, summary, hint, data, link })
const doc = (checks: Schemas['CheckOut'][]): Schemas['Doctor'] => ({
  version: 1,
  checks,
  summary: {
    ok: checks.filter((c) => c.status === 'ok').length,
    info: checks.filter((c) => c.status === 'info').length,
    warn: checks.filter((c) => c.status === 'warn').length,
    fail: 0,
  },
})
const show = () => render(<MemoryRouter><Doctor /></MemoryRouter>)
const CHECKS = [
  check('storage.roots', 'ok', 'roots are writable'),
  check('ipv6.accept_ra', 'warn', 'accept_ra is off', 'hull doctor --fix ipv6.accept_ra'),
  check('apps.drift', 'warn', 'drift: a (digest); b (extra)', 'redeploy a, b to restore the managed state', {
    apps: { a: ['digest'], b: ['extra'] },
  }),
]

test('checks are grouped by id prefix with status, summary and hint', async () => {
  stubFetch({ 'POST /api/system/doctor': res(doc(CHECKS)) })
  show()
  const storage = within(await screen.findByRole('region', { name: 'Storage' }))
  expect(storage.getByText('roots are writable', { exact: false })).toBeInTheDocument()
  expect(storage.getByText('ok')).toBeInTheDocument()
  const apps = within(screen.getByRole('region', { name: 'Apps' }))
  expect(apps.getByText(/drift: a \(digest\)/)).toBeInTheDocument()
  expect(apps.getByText('redeploy a, b to restore the managed state')).toBeInTheDocument()
  expect(screen.getAllByRole('heading', { level: 2 }).map((h) => h.textContent)).toEqual(['Storage', 'IPv6', 'Apps'])
})

test('Run again runs the doctor again and shows the new result', async () => {
  let n = 0
  const f = stubFetch({
    'POST /api/system/doctor': () => {
      n += 1
      return res(doc([check('storage.roots', 'ok', n === 1 ? 'first run' : 'second run')]))
    },
  })
  show()
  expect(await screen.findByText(/first run/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Run again' }))
  expect(await screen.findByText(/second run/)).toBeInTheDocument()
  expect(f.mock.calls.filter((c) => c[0] === '/api/system/doctor')).toHaveLength(2)
})

test('the apps.drift row links each app to its detail page', async () => {
  stubFetch({ 'POST /api/system/doctor': res(doc(CHECKS)) })
  show()
  const apps = within(await screen.findByRole('region', { name: 'Apps' }))
  expect(apps.getByRole('link', { name: 'a' })).toHaveAttribute('href', '/apps/a')
  expect(apps.getByRole('link', { name: 'b' })).toHaveAttribute('href', '/apps/b')
})

test('a CLI-only fix is shown as the command text and is not a button', async () => {
  stubFetch({ 'POST /api/system/doctor': res(doc(CHECKS)) })
  show()
  const cmd = await screen.findByText('hull doctor --fix ipv6.accept_ra')
  expect(cmd.tagName).toBe('CODE')
  expect(screen.queryByRole('button', { name: /fix/i })).toBeNull()
  expect(screen.getAllByRole('button').map((b) => b.textContent)).toEqual(['Run again'])
})

test('an error from the doctor is shown', async () => {
  stubFetch({ 'POST /api/system/doctor': res({ code: 'conflict', message: 'a doctor run is already in progress' }, 409) })
  show()
  expect(await screen.findByRole('alert')).toHaveTextContent('already in progress')
})

test('an unknown doctor key renders as an ordinary row in its own group', async () => {
  const unknown = check('future.brand_new_check', 'fail', 'something new is wrong', 'look at the new thing', { anything: [1, 2] })
  stubFetch({ 'POST /api/system/doctor': res(doc([...CHECKS, check('os.time_sync', 'warn', 'clock is not synchronised'), unknown])) })
  show()
  const future = within(await screen.findByRole('region', { name: 'Future' }))
  const row = within(future.getByRole('row', { name: /future\.brand_new_check/ }))
  expect(row.getByText('fail')).toBeInTheDocument()
  expect(row.getByText('something new is wrong')).toBeInTheDocument()
  expect(row.getByText('look at the new thing')).toBeInTheDocument()
  expect(within(screen.getByRole('region', { name: 'OS' })).getByText('clock is not synchronised')).toBeInTheDocument()
  expect(screen.getAllByRole('button').map((b) => b.textContent)).toEqual(['Run again'])
})

test('a hull hint is text in its row, not a button or a link', async () => {
  stubFetch({ 'POST /api/system/doctor': res(doc(CHECKS)) })
  show()
  const row = within((await screen.findAllByRole('row', { name: /ipv6\.accept_ra/ }))[0])
  expect(row.getByText('hull doctor --fix ipv6.accept_ra').tagName).toBe('CODE')
  expect(row.queryByRole('button')).toBeNull()
  expect(row.queryByRole('link')).toBeNull()
})

test('an info note is its own category: shown, counted, and never a Fix it link', async () => {
  stubFetch({
    'POST /api/system/doctor': res(doc([
      check('storage.roots', 'ok', 'roots are writable'),
      check('storage.fs_type', 'info', 'data_root is cifs: a network share', 'mount it locally to silence this'),
    ])),
  })
  show()
  const storage = within(await screen.findByRole('region', { name: 'Storage' }))
  const row = within(storage.getAllByRole('row')[2])
  expect(row.getByText('info')).toBeInTheDocument()
  expect(row.getByText(/a network share/)).toBeInTheDocument()
  expect(row.queryByText(/mount it locally to silence this/)).toBeNull()
  expect(row.queryByRole('link', { name: 'Fix it' })).toBeNull()
  expect(await screen.findByText('2 checks: 1 ok, 1 info, 0 warn, 0 fail')).toBeInTheDocument()
})

test('the header sums the checks while the result is shown', async () => {
  stubFetch({ 'POST /api/system/doctor': res(doc(CHECKS)) })
  show()
  expect(await screen.findByText('3 checks: 1 ok, 2 warn, 0 fail')).toBeInTheDocument()
})

test('a warn or fail with a fix page offers "Fix it"; an ok check never does', async () => {
  stubFetch({
    'POST /api/system/doctor': res(doc([
      check('storage.free_space', 'warn', 'low free space', 'free space on /srv', {}, '/settings/storage'),
      check('storage.roots', 'ok', 'roots are writable'),
    ])),
  })
  show()
  const storage = within(await screen.findByRole('region', { name: 'Storage' }))
  const warn = within(storage.getAllByRole('row')[1])
  expect(warn.getByRole('link', { name: 'Fix it' })).toHaveAttribute('href', '/settings/storage')
  const ok = within(storage.getAllByRole('row')[2])
  expect(ok.queryByRole('link', { name: 'Fix it' })).toBeNull()
})

test('a fix target that is not a plain in-app path is never linked', async () => {
  stubFetch({
    'POST /api/system/doctor': res(doc([
      check('storage.free_space', 'warn', 'low free space', null, {}, 'javascript:alert(1)'),
      check('vpn.applied', 'fail', 'an app runs outside the tunnel', null, {}, '//evil.example/x'),
    ])),
  })
  show()
  await screen.findByRole('region', { name: 'Storage' })
  expect(screen.queryByRole('link', { name: 'Fix it' })).toBeNull()
})
