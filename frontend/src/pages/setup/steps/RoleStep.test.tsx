import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { res, sent, stubFetch } from '../../../test/helpers'
import { renderAt } from '../../../test/render'
import { stepProps } from '../../../test/stepProps'
import { newShared } from '../steps'
import { RoleStep, RoleSummary } from './RoleStep'

beforeEach(() => { document.cookie = 'hull_csrf=tok' })
afterEach(() => vi.unstubAllGlobals())

const body = (f: ReturnType<typeof stubFetch>, key: string) => JSON.parse(sent(f, key)?.body as string)
const writes = (f: ReturnType<typeof stubFetch>) =>
  f.mock.calls.filter(([, init]) => ['PUT', 'POST'].includes((init as RequestInit | undefined)?.method ?? ''))
const PUT = 'PUT /api/settings/federation'
const PUSH = 'GET /api/observe/push'
const push = (receiver_ready: boolean) =>
  res({ role: 'off', hub_url: null, push_logs: true, token_present: false, receiver_ready })

test('Standalone is the default and advances with no API write', async () => {
  const f = stubFetch({})
  const p = stepProps()
  renderAt(<RoleStep {...p} />, '/setup')
  expect(screen.getByRole('radio', { name: /Standalone \(default, recommended\)/ })).toBeChecked()
  await userEvent.click(screen.getByRole('button', { name: 'Continue' }))
  await waitFor(() => expect(p.onDone).toHaveBeenCalled())
  expect(writes(f)).toHaveLength(0)
  expect(p.shared.federation).toEqual({ role: 'off' })
  render(<RoleSummary shared={p.shared} />)
  expect(screen.getByText('Federation: Standalone.')).toBeInTheDocument()
})

test('hub saves only the role and points at Observe settings for agents', async () => {
  const f = stubFetch({ [PUT]: res({}), [PUSH]: push(true) })
  const p = stepProps()
  renderAt(<RoleStep {...p} />, '/setup')
  await userEvent.click(screen.getByRole('radio', { name: 'Hub' }))
  expect(await screen.findByText(/mint its push token there/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Continue' }))
  await waitFor(() => expect(p.onDone).toHaveBeenCalled())
  expect(body(f, PUT)).toEqual({ role: 'hub' })
  expect(writes(f)).toHaveLength(1)
  expect(p.shared.federation).toEqual({ role: 'hub' })
  render(<RoleSummary shared={p.shared} />)
  expect(screen.getByText('Federation: Hub.')).toBeInTheDocument()
})

test('spoke needs a hub URL, saves it with the role, and says how the push token is stored', async () => {
  const f = stubFetch({ [PUT]: res({}), [PUSH]: push(true) })
  const p = stepProps()
  renderAt(<RoleStep {...p} />, '/setup')
  await userEvent.click(screen.getByRole('radio', { name: 'Spoke' }))
  expect(await screen.findByText('hull federation push-token set')).toBeInTheDocument()
  expect(screen.queryByLabelText(/token/i)).not.toBeInTheDocument() // the wizard takes no token

  await userEvent.click(screen.getByRole('button', { name: 'Continue' }))
  expect(await screen.findByText('A spoke needs a base URL.')).toBeInTheDocument()
  expect(writes(f)).toHaveLength(0)

  await userEvent.type(screen.getByLabelText('Hub URL'), 'https://hub.example.com/api')
  await userEvent.click(screen.getByRole('button', { name: 'Continue' }))
  expect(await screen.findByText('Use the host only, with no path, query or fragment.')).toBeInTheDocument()
  expect(writes(f)).toHaveLength(0)

  await userEvent.clear(screen.getByLabelText('Hub URL'))
  await userEvent.type(screen.getByLabelText('Hub URL'), ' https://hub.example.com ')
  await userEvent.click(screen.getByRole('button', { name: 'Continue' }))
  await waitFor(() => expect(p.onDone).toHaveBeenCalled())
  expect(body(f, PUT)).toEqual({ role: 'spoke', hub_url: 'https://hub.example.com' })
  expect(p.shared.federation).toEqual({ role: 'spoke', hubUrl: 'https://hub.example.com' })
  render(<RoleSummary shared={p.shared} />)
  expect(screen.getByText('Federation: Spoke (pushes to https://hub.example.com).')).toBeInTheDocument()
})

test('before the push receiver ships neither role is told to mint or store a token', async () => {
  stubFetch({ [PUSH]: push(false) })
  renderAt(<RoleStep {...stepProps()} />, '/setup')
  await userEvent.click(screen.getByRole('radio', { name: 'Hub' }))
  expect(await screen.findByText(/push tokens become available when the push receiver ships/)).toBeInTheDocument()
  expect(screen.queryByText(/mint its push token/)).not.toBeInTheDocument()
  await userEvent.click(screen.getByRole('radio', { name: 'Spoke' }))
  expect(await screen.findByText(/there is no token to store/)).toBeInTheDocument()
  expect(screen.queryByText(/hull federation push-token set/)).not.toBeInTheDocument()
  expect(screen.queryByText(/hull observe agent token mint/)).not.toBeInTheDocument()
})

test('guidance stays on the held-back wording when the receiver state cannot be read', async () => {
  stubFetch({}) // GET /api/observe/push answers 404
  renderAt(<RoleStep {...stepProps()} />, '/setup')
  await userEvent.click(screen.getByRole('radio', { name: 'Spoke' }))
  expect(await screen.findByText(/there is no token to store/)).toBeInTheDocument()
})

test('a hub URL the browser would repair but the server refuses is stopped before anything is sent', async () => {
  const f = stubFetch({ [PUT]: res({}), [PUSH]: push(true) })
  const p = stepProps()
  renderAt(<RoleStep {...p} />, '/setup')
  await userEvent.click(screen.getByRole('radio', { name: 'Spoke' }))
  const url = screen.getByLabelText('Hub URL')
  for (const bad of ['https:\\\\hub.example.com', 'https:/hub.example.com', 'https://hub .example.com', 'http://hub.example.com', 'hub.example.com']) {
    await userEvent.clear(url)
    await userEvent.type(url, bad)
    await userEvent.click(screen.getByRole('button', { name: 'Continue' }))
    expect(await screen.findByText(/Remove the spaces and backslashes|Start with https:\/\/|never sent over plain http/)).toBeInTheDocument()
  }
  expect(writes(f)).toHaveLength(0)
  expect(p.onDone).not.toHaveBeenCalled()
})

test('leaving a saved hub for standalone clears the role on the server', async () => {
  const f = stubFetch({ [PUT]: res({}) })
  const shared = newShared()
  shared.federation = { role: 'hub' }
  const p = stepProps({ shared })
  renderAt(<RoleStep {...p} />, '/setup')
  await userEvent.click(screen.getByRole('radio', { name: /Standalone/ }))
  await userEvent.click(screen.getByRole('button', { name: 'Continue' }))
  await waitFor(() => expect(p.onDone).toHaveBeenCalled())
  expect(body(f, PUT)).toEqual({ role: 'off' })
})

test('a refused save keeps the step and shows the API text', async () => {
  stubFetch({ [PUT]: res({ code: 'conflict', message: 'locked by the operator' }, 409) })
  const p = stepProps()
  renderAt(<RoleStep {...p} />, '/setup')
  await userEvent.click(screen.getByRole('radio', { name: 'Hub' }))
  await userEvent.click(screen.getByRole('button', { name: 'Continue' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('locked by the operator')
  expect(p.onDone).not.toHaveBeenCalled()
})
