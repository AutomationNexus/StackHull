import { screen, within } from '@testing-library/react'
import { expect, test } from 'vitest'
import { renderAt } from '../../test/render'
import { JobLines } from './JobLines'
import { MAX_MISSES } from './useJobLines'

test('a line names the app, its state, its job and why it failed; one that cannot be read says so', () => {
  renderAt(<JobLines label="Earlier jobs" lines={[
    { id: '1', name: 'Plex', jobId: 1, status: 'failed', text: 'no space', misses: 0 },
    { id: '2', name: 'Radarr', jobId: null, status: 'refused', text: 'a job is running', misses: 0 },
    { id: '3', name: 'Sonarr', jobId: 3, status: 'running', misses: MAX_MISSES },
  ]} />, '/apps')
  const [plex, radarr, sonarr] = within(screen.getByRole('list', { name: 'Earlier jobs' })).getAllByRole('listitem')
  expect(plex).toHaveTextContent('no space')
  expect(within(plex).getByText('failed').closest('.badge')).toHaveAttribute('data-tone', 'fail')
  expect(within(plex).getByRole('link', { name: 'Job 1' })).toHaveAttribute('href', '/jobs/1')
  expect(within(radarr).queryByRole('link')).toBeNull()
  expect(within(sonarr).getByRole('alert')).toHaveTextContent('Could not read how it ended')
})
