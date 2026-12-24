import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import { res, sent, stubFetch } from '../../test/helpers'
import { ChosenAppsDialog } from './ChosenAppsDialog'

afterEach(() => vi.unstubAllGlobals())

const apps = res({ apps: [{ id: 'sonarr', installed: true }, { id: 'lidarr', installed: false }] })

test('lists the installed apps, needs one, and sends the pin', async () => {
  const f = stubFetch({ 'GET /api/apps': apps, 'POST /api/backups/run': res({ job_id: 5 }, 202) })
  const onStarted = vi.fn()
  render(<ChosenAppsDialog onStarted={onStarted} onCancel={vi.fn()} />)
  fireEvent.click(await screen.findByRole('checkbox', { name: 'sonarr' }))
  expect(screen.queryByRole('checkbox', { name: 'lidarr' })).toBeNull()
  fireEvent.click(screen.getByRole('checkbox', { name: 'Pin this set, so retention never deletes it' }))
  fireEvent.click(screen.getByRole('button', { name: 'Back up' }))
  await vi.waitFor(() => expect(onStarted).toHaveBeenCalledWith(5))
  expect(JSON.parse(String(sent(f, 'POST /api/backups/run')?.body))).toEqual({ apps: ['sonarr'], pinned: true })
})

test('nothing ticked can not be sent, and a refusal stays in the dialog', async () => {
  stubFetch({ 'GET /api/apps': apps, 'POST /api/backups/run': res({ code: 'not_found', message: 'sonarr is not installed' }, 404) })
  const onStarted = vi.fn()
  render(<ChosenAppsDialog onStarted={onStarted} onCancel={vi.fn()} />)
  expect(screen.getByRole('button', { name: 'Back up' })).toBeDisabled()
  fireEvent.click(await screen.findByRole('checkbox', { name: 'sonarr' }))
  fireEvent.click(screen.getByRole('button', { name: 'Back up' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('sonarr is not installed')
  expect(onStarted).not.toHaveBeenCalled()
})
