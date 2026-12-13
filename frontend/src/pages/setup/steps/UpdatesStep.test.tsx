import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { res, sent, stubFetch } from '../../../test/helpers'
import { renderAt } from '../../../test/render'
import { stepProps } from '../../../test/stepProps'
import { UpdatesStep, UpdatesSummary } from './UpdatesStep'

beforeEach(() => {
  document.cookie = 'hull_csrf=tok'
})
afterEach(() => vi.unstubAllGlobals())

const KEY = 'PUT /api/settings/updates'

test('defaults to Safe auto and saves notify_only_default: false', async () => {
  const f = stubFetch({ [KEY]: res({}) })
  const p = stepProps()
  renderAt(<UpdatesStep {...p} />, '/setup')
  expect(screen.getByRole('radio', { name: /Safe auto \(recommended, default\)/ })).toBeChecked()
  expect(screen.getByRole('radio', { name: 'Notify me' })).not.toBeChecked()
  expect(screen.getByRole('radio', { name: 'Manual' })).not.toBeChecked()
  await userEvent.click(screen.getByRole('button', { name: 'Continue' }))
  await waitFor(() => expect(p.onDone).toHaveBeenCalled())
  expect(JSON.parse(sent(f, KEY)?.body as string)).toEqual({ notify_only_default: false })
  expect(p.shared.updates).toBe('safe')
  render(<UpdatesSummary shared={p.shared} />)
  expect(screen.getByText('Updates: Safe auto')).toBeInTheDocument()
})

test('Notify me saves notify_only_default: true and the summary says so', async () => {
  const f = stubFetch({ [KEY]: res({}) })
  const p = stepProps()
  renderAt(<UpdatesStep {...p} />, '/setup')
  await userEvent.click(screen.getByRole('radio', { name: 'Notify me' }))
  await userEvent.click(screen.getByRole('button', { name: 'Continue' }))
  await waitFor(() => expect(p.onDone).toHaveBeenCalled())
  expect(JSON.parse(sent(f, KEY)?.body as string)).toEqual({ notify_only_default: true })
  expect(p.shared.updates).toBe('notify')
  render(<UpdatesSummary shared={p.shared} />)
  expect(screen.getByText('Updates: Notify me')).toBeInTheDocument()
})

test('Manual is notify-only on the server but keeps its own summary', async () => {
  const f = stubFetch({ [KEY]: res({}) })
  const p = stepProps()
  renderAt(<UpdatesStep {...p} />, '/setup')
  await userEvent.click(screen.getByRole('radio', { name: 'Manual' }))
  await userEvent.click(screen.getByRole('button', { name: 'Continue' }))
  await waitFor(() => expect(p.onDone).toHaveBeenCalled())
  expect(JSON.parse(sent(f, KEY)?.body as string)).toEqual({ notify_only_default: true })
  expect(p.shared.updates).toBe('manual')
  render(<UpdatesSummary shared={p.shared} />)
  expect(screen.getByText('Updates: Manual')).toBeInTheDocument()
})

test('a failed save shows the API message and stays on the step', async () => {
  stubFetch({ [KEY]: res({ code: 'internal', message: 'the update window is not set' }, 500) })
  const p = stepProps()
  renderAt(<UpdatesStep {...p} />, '/setup')
  await userEvent.click(screen.getByRole('button', { name: 'Continue' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('the update window is not set')
  expect(p.onDone).not.toHaveBeenCalled()
  expect(p.shared.updates).toBeUndefined()
  expect(screen.getByRole('button', { name: 'Continue' })).toBeEnabled()
})
