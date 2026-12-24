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
/** The row of one check, by its id. */
const rowOf = async (id: string) => within((await screen.findByText(id)).closest('li') as HTMLElement)
const show = () => render(<MemoryRouter><Doctor /></MemoryRouter>)
const CHECKS = [
  check('storage.roots', 'ok', 'roots are writable'),
  check('ipv6.accept_ra', 'warn', 'accept_ra is off', 'hull doctor --fix ipv6.accept_ra'),
  check('apps.drift', 'warn', 'drift: a (digest); b (extra)', 'redeploy a, b to restore the managed state', {
    apps: { a: ['digest'], b: ['extra'] },
  }),
]

test('failures and warnings come first, and the checks that passed are folded per group', async () => {
  stubFetch({ 'POST /api/system/doctor': res(doc([...CHECKS, check('dns.zone', 'fail', 'the zone does not answer', 'check the token'),
    check('storage.space', 'ok', 'enough free space'), check('os.kernel', 'ok', 'kernel 6.8')])) })
  show()
  const problems = within(await screen.findByRole('region', { name: 'Needs a look (3)' }))
  expect(problems.getAllByRole('listitem').map((li) => within(li).getByText(/^(Failed|Warning)$/).textContent)).toEqual(['Failed', 'Warning', 'Warning'])
  expect(problems.getAllByRole('listitem')[0]).toHaveTextContent('the zone does not answer')
  expect(problems.getByText(/drift: a \(digest\)/)).toBeInTheDocument()
  expect(problems.getByText('redeploy a, b to restore the managed state')).toBeInTheDocument()
  expect(problems.queryByText(/roots are writable/)).toBeNull()
  const passed = screen.getByRole('region', { name: 'Passed (3)' })
  const groups = [...passed.querySelectorAll('details')]
  expect(groups.map((d) => d.querySelector('summary')?.textContent)).toEqual(['Storage2 passed', 'OS1 passed'])
  expect(groups.every((d) => !d.open)).toBe(true) // folded until asked for
  expect(within(groups[0]).getByText('roots are writable')).toBeInTheDocument()
  expect(within(groups[0]).getByText('storage.roots').tagName).toBe('CODE')
  expect(screen.getAllByRole('heading', { level: 2 }).map((h) => h.textContent)).toEqual(['Needs a look (3)', 'Passed (3)'])
})

test('with nothing wrong the page says so', async () => {
  stubFetch({ 'POST /api/system/doctor': res(doc([check('storage.roots', 'ok', 'roots are writable')])) })
  show()
  expect(await screen.findByRole('heading', { name: 'Nothing needs a look.' })).toBeInTheDocument()
  expect(screen.getByRole('region', { name: 'Passed (1)' })).toBeInTheDocument()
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
  const drift = await rowOf('apps.drift')
  expect(drift.getByRole('link', { name: 'a' })).toHaveAttribute('href', '/apps/a')
  expect(drift.getByRole('link', { name: 'b' })).toHaveAttribute('href', '/apps/b')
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

test('an unknown doctor key renders as an ordinary row, named by its own group', async () => {
  const unknown = check('future.brand_new_check', 'fail', 'something new is wrong', 'look at the new thing', { anything: [1, 2] })
  stubFetch({ 'POST /api/system/doctor': res(doc([...CHECKS, check('os.time_sync', 'warn', 'clock is not synchronised'), unknown])) })
  show()
  const row = await rowOf('future.brand_new_check')
  expect(row.getByText('Failed')).toBeInTheDocument()
  expect(row.getByText('something new is wrong')).toBeInTheDocument()
  expect(row.getByText('look at the new thing')).toBeInTheDocument()
  expect(row.getByText(/^Future/)).toBeInTheDocument()
  const os = await rowOf('os.time_sync')
  expect(os.getByText('clock is not synchronised')).toBeInTheDocument()
  expect(os.getByText(/^OS/)).toBeInTheDocument()
  expect(screen.getAllByRole('button').map((b) => b.textContent)).toEqual(['Run again'])
})

test('a hull hint is text in its row, not a button or a link', async () => {
  stubFetch({ 'POST /api/system/doctor': res(doc(CHECKS)) })
  show()
  const row = await rowOf('ipv6.accept_ra')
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
  const notes = within(await screen.findByRole('region', { name: 'Good to know (1)' }))
  const row = within(notes.getByRole('listitem'))
  expect(row.getByText('Note')).toBeInTheDocument()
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
  const warn = await rowOf('storage.free_space')
  expect(warn.getByRole('link', { name: 'Fix it' })).toHaveAttribute('href', '/settings/storage')
  const ok = await rowOf('storage.roots')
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
  await screen.findByText('storage.free_space')
  expect(screen.queryByRole('link', { name: 'Fix it' })).toBeNull()
})
