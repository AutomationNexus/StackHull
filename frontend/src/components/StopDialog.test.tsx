import { fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { held, res, sent, stubFetch } from '../test/helpers'
import { StopDialog } from './StopDialog'

beforeEach(() => {
  document.cookie = 'hull_csrf=tok'
})
afterEach(() => vi.unstubAllGlobals())

const dependents = { app: 'plex', required_by: ['overseerr'], linked_by: ['sonarr', 'radarr'], confirm_required: true }

test('names each non-empty list in its own sentence and leaves empty ones out', () => {
  const first = render(<StopDialog appId="plex" name="Plex" verb="stop" dependents={dependents} onClose={vi.fn()} onStarted={vi.fn()} />)
  expect(screen.getByRole('dialog', { name: 'Stop Plex' })).toBeInTheDocument()
  expect(screen.getByText('Needed by: overseerr')).toBeInTheDocument()
  expect(screen.getByText('Linked apps that lose it: sonarr, radarr')).toBeInTheDocument()

  first.unmount()
  render(
    <StopDialog appId="plex" name="Plex" verb="stop"
      dependents={{ app: 'plex', required_by: [], linked_by: ['sonarr'], confirm_required: true }}
      onClose={vi.fn()} onStarted={vi.fn()} />)
  expect(screen.queryByText(/^Needed by:/)).toBeNull()
  expect(screen.getByText('Linked apps that lose it: sonarr')).toBeInTheDocument()
})

test('a stop with nothing depending on it asks plainly and confirms with ?confirm=true', async () => {
  const onStarted = vi.fn()
  const f = stubFetch({ 'POST /api/apps/plex/stop?confirm=true': res({ job_id: 7 }, 202) })
  render(
    <StopDialog appId="plex" name="Plex" verb="stop"
      dependents={{ app: 'plex', required_by: [], linked_by: [], confirm_required: true }}
      onClose={vi.fn()} onStarted={onStarted} />)
  expect(screen.getByText('Stop Plex?')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Stop Plex' }))
  expect(onStarted).toHaveBeenCalledWith(7)
  expect(sent(f, 'POST /api/apps/plex/stop?confirm=true')?.headers['X-CSRF-Token']).toBe('tok')
})

test('cancel closes the dialog and posts nothing', async () => {
  const onClose = vi.fn()
  const f = stubFetch({})
  render(<StopDialog appId="plex" name="Plex" verb="stop" dependents={dependents} onClose={onClose} onStarted={vi.fn()} />)
  await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
  expect(onClose).toHaveBeenCalled()
  expect(f).not.toHaveBeenCalled()
})

test('a restart is confirmed with a primary button and notes the brief webhook interruption', async () => {
  render(<StopDialog appId="plex" name="Plex" verb="restart" dependents={dependents} onClose={vi.fn()} onStarted={vi.fn()} />)
  expect(screen.getByRole('button', { name: 'Restart Plex' })).toHaveClass('btn-primary')
  expect(screen.getByRole('note')).toHaveTextContent(/webhook sinks/)
})

test('a refused confirm shows the server message and keeps the dialog open', async () => {
  stubFetch({
    'POST /api/apps/plex/stop?confirm=true': res({ code: 'has_dependents', message: 'plex is needed by: overseerr' }, 409),
  })
  const onStarted = vi.fn()
  render(<StopDialog appId="plex" name="Plex" verb="stop" dependents={dependents} onClose={vi.fn()} onStarted={onStarted} />)
  await userEvent.click(screen.getByRole('button', { name: 'Stop Plex' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('plex is needed by: overseerr')
  expect(onStarted).not.toHaveBeenCalled()
  expect(screen.getByRole('dialog', { name: 'Stop Plex' })).toBeInTheDocument()
})

test('while the stop is asked for, the dialog stays: a refusal must have somewhere to show', async () => {
  const stop = held(res({ code: 'has_dependents', message: 'plex is needed by: overseerr' }, 409))
  stubFetch({ 'POST /api/apps/plex/stop?confirm=true': stop.route })
  const onClose = vi.fn()
  render(<StopDialog appId="plex" name="Plex" verb="stop" dependents={dependents} onClose={onClose} onStarted={vi.fn()} />)
  await userEvent.click(screen.getByRole('button', { name: 'Stop Plex' }))
  expect(screen.getByRole('button', { name: 'Cancel' })).toBeDisabled()
  fireEvent(screen.getByRole('dialog'), new Event('cancel', { cancelable: true }))
  expect(onClose).not.toHaveBeenCalled()
  await stop.answer()
  expect(screen.getByRole('alert')).toHaveTextContent('plex is needed by: overseerr')
  await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
  expect(onClose).toHaveBeenCalledTimes(1)
})
