import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { res, sent, stubEventSource, stubFetch } from '../../../test/helpers'
import { renderAt } from '../../../test/render'
import { check, emitOn, stepProps } from '../../../test/stepProps'
import { NetworkStep } from './NetworkStep'

beforeEach(() => {
  document.cookie = 'hull_csrf=tok'
  stubEventSource()
})
afterEach(() => vi.unstubAllGlobals())

const SENTINEL = 'SENTINEL-ULA-WARNING-FROM-API'
const KEY = 'POST /api/system/setup/preflight'
const preflight = (ula: string | null = null) =>
  res({ checks: [check('docker.daemon'), check('storage.roots')], defaults: {}, ula_warning: ula })

test('the ula warning is the text the API returned', async () => {
  stubFetch({ [KEY]: preflight(SENTINEL) })
  renderAt(<NetworkStep {...stepProps()} />, '/setup')
  await userEvent.click(screen.getByLabelText('ULA'))
  expect(await screen.findByText(SENTINEL)).toBeInTheDocument()
  expect(screen.getByText('docker.daemon: ok, docker.daemon summary')).toBeInTheDocument()
  expect(screen.queryByText(/storage.roots/)).toBeNull()
})

test('off and routed show their warnings, and routed requires a subnet', async () => {
  renderAt(<NetworkStep {...stepProps()} />, '/setup')
  await userEvent.click(screen.getByLabelText('Off'))
  expect(screen.getByText('Containers get IPv4 only.')).toBeInTheDocument()
  await userEvent.click(screen.getByLabelText('Routed'))
  expect(screen.getByText(/needs a delegated prefix \(or NDP proxy\)/)).toBeInTheDocument()
  expect(screen.getByRole('alert')).toHaveTextContent('requires an IPv6 subnet')
  expect(screen.getByRole('button', { name: 'Continue' })).toBeDisabled()
  await userEvent.type(screen.getByLabelText('IPv6 subnet (optional)'), '2001:db8:1::/64')
  expect(screen.getByRole('button', { name: 'Continue' })).toBeEnabled()
})

test('Continue starts the setup job with the chosen values, and a finished job moves on', async () => {
  const f = stubFetch({ 'POST /api/system/setup': res({ job_id: 4 }, 202) })
  const es = stubEventSource()
  const p = stepProps()
  p.shared.values = { config_root: '/srv/c', data_root: '/srv/d' }
  p.shared.fix = true
  renderAt(<NetworkStep {...p} />, '/setup')
  await userEvent.click(screen.getByRole('button', { name: 'Continue' }))
  expect(await screen.findByRole('region', { name: 'Job 4' })).toBeInTheDocument()
  const init = sent(f, 'POST /api/system/setup')
  expect(JSON.parse(init?.body as string)).toEqual({
    config_root: '/srv/c', data_root: '/srv/d', v6_mode: 'nat66', fix_ownership: true,
  })
  expect(init?.headers['X-CSRF-Token']).toBe('tok')
  await emitOn(es, 0, { type: 'status', status: 'succeeded' })
  await waitFor(() => expect(p.onDone).toHaveBeenCalled())
})

test('a failed job keeps its log on screen and offers Continue again', async () => {
  stubFetch({ 'POST /api/system/setup': res({ job_id: 4 }, 202) })
  const es = stubEventSource()
  const p = stepProps()
  renderAt(<NetworkStep {...p} />, '/setup')
  await userEvent.click(screen.getByRole('button', { name: 'Continue' }))
  await screen.findByRole('region', { name: 'Job 4' })
  expect(screen.getByRole('button', { name: 'Continue' })).toBeDisabled()
  await emitOn(es, 0, { type: 'status', status: 'failed' })
  await waitFor(() => expect(screen.getByRole('button', { name: 'Continue' })).toBeEnabled())
  expect(screen.getByRole('region', { name: 'Job 4' })).toBeInTheDocument()
  expect(screen.getByRole('alert')).toHaveTextContent('Setup did not finish')
  expect(p.onDone).not.toHaveBeenCalled()
})
