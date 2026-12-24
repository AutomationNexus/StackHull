import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type { Schemas } from '../../api/client'
import { res, sent, stubFetch } from '../../test/helpers'
import { StalwartExchange } from './StalwartExchange'

const PATH = '/api/stalwart/exchange'
const state = (o: Partial<Schemas['ExchangeOut']> = {}) => ({ installed: true, applicable: true, enabled: false, roles_current: true, ...o })
const show = (busy = false) => {
  const onJob = vi.fn()
  render(<StalwartExchange busy={busy} onJob={onJob} />)
  return onJob
}
const body = (f: ReturnType<typeof stubFetch>) => JSON.parse(sent(f, `POST ${PATH}`)!.body as string)

beforeEach(() => { document.cookie = 'hull_csrf=tok' })
afterEach(() => vi.unstubAllGlobals())

test.each([{ installed: false }, { applicable: false }])('hidden where it does not apply: %o', async (o) => {
  const f = stubFetch({ [`GET ${PATH}`]: res(state(o)) })
  show()
  await waitFor(() => expect(f).toHaveBeenCalled())
  expect(screen.queryByRole('heading')).toBeNull()
})

test('turning it on asks first and says what it costs', async () => {
  const f = stubFetch({ [`GET ${PATH}`]: res(state({ roles_current: false })), [`POST ${PATH}`]: res({ job_id: 4 }, 202) })
  const onJob = show()
  const toggle = await screen.findByRole('checkbox', { name: /Exchange \(ActiveSync\)/ })
  expect(toggle).not.toBeChecked()
  expect(screen.getByText(/Stalwart restarts once/)).toBeVisible()
  expect(screen.getByText(/permissions Exchange needs are not up to date/)).toBeVisible()
  await userEvent.click(toggle)
  expect(screen.getByRole('dialog', { name: 'Turn on Exchange?' })).toHaveTextContent('open to the internet')
  expect(sent(f, `POST ${PATH}`)).toBeUndefined()
  expect(toggle).not.toBeChecked()
  await userEvent.click(screen.getByRole('button', { name: 'Turn on Exchange' }))
  await waitFor(() => expect(onJob).toHaveBeenCalledWith(4))
  expect(body(f)).toEqual({ enabled: true })
})

test('an unknown state offers both ways', async () => {
  const f = stubFetch({ [`GET ${PATH}`]: res(state({ enabled: null })), [`POST ${PATH}`]: res({ job_id: 5 }, 202) })
  const onJob = show()
  expect(await screen.findByText('Stalwart did not say if Exchange is on.')).toBeVisible()
  expect(screen.getByRole('button', { name: 'Turn on' })).toBeEnabled()
  await userEvent.click(screen.getByRole('button', { name: 'Turn off' }))
  await waitFor(() => expect(onJob).toHaveBeenCalledWith(5))
  expect(body(f)).toEqual({ enabled: false })
})

test('a refusal is shown and the switch stays as it was', async () => {
  stubFetch({ [`GET ${PATH}`]: res(state({ enabled: true })), [`POST ${PATH}`]: res({ code: 'conflict', message: 'another job is running' }, 409) })
  const onJob = show()
  await userEvent.click(await screen.findByRole('checkbox'))
  expect(await screen.findByRole('alert')).toHaveTextContent('another job is running')
  expect(screen.getByRole('checkbox')).toBeChecked()
  expect(onJob).not.toHaveBeenCalled()
})

test('off while a job runs', async () => {
  stubFetch({ [`GET ${PATH}`]: res(state()) })
  show(true)
  expect(await screen.findByRole('checkbox')).toBeDisabled()
})

test('a failed read is an error', async () => {
  stubFetch({ [`GET ${PATH}`]: res({ code: 'internal', message: 'it broke' }, 500) })
  show()
  expect(await screen.findByRole('alert')).toHaveTextContent('it broke')
})
