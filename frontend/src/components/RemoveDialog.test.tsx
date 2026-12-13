import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { res, stubFetch } from '../test/helpers'
import { RemoveDialog } from './RemoveDialog'

beforeEach(() => {
  document.cookie = 'hull_csrf=tok'
})
afterEach(() => vi.unstubAllGlobals())

const preview = {
  app: 'radarr', lines: ['Stops and removes the containers'], required_by: [],
  links: [
    { link_id: 1, consumer: 'radarr', provider: 'qbittorrent', capability: 'torrent-client',
      managed_refs: [{ kind: 'download_client', id: '3', name: 'qBittorrent' }] },
    { link_id: 2, consumer: 'radarr', provider: 'prowlarr', capability: 'indexer', managed_refs: [] },
  ],
  releases: { ports: ['7878/tcp on 10.0.0.5'], addresses: ['radarr ipv4: 172.20.0.9'] },
  keeps: 'config and data stay',
}

test('lists the managed entries, what is released and that config stays', async () => {
  const onStarted = vi.fn()
  stubFetch({ 'POST /api/apps/radarr/remove': res({ job_id: 3 }, 202) })
  render(<RemoveDialog preview={preview} name="Radarr" onClose={vi.fn()} onStarted={onStarted} />)
  expect(screen.getByText('download_client "qBittorrent" in qbittorrent (torrent-client)')).toBeInTheDocument()
  expect(screen.queryByText(/indexer/)).toBeNull()
  expect(screen.getByText('7878/tcp on 10.0.0.5')).toBeInTheDocument()
  expect(screen.getByText('radarr ipv4: 172.20.0.9')).toBeInTheDocument()
  expect(screen.getByText('Config and data stay.')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Confirm remove' }))
  expect(onStarted).toHaveBeenCalledWith(3)
})

test('says when nothing is deleted elsewhere and shows dependents', () => {
  render(<RemoveDialog preview={{ ...preview, links: [], required_by: ['overseerr'], releases: {} }} name="Radarr"
    onClose={vi.fn()} onStarted={vi.fn()} />)
  expect(screen.getByText(/Entries you made yourself are never touched/)).toBeInTheDocument()
  expect(screen.getByRole('alert')).toHaveTextContent('Required by: overseerr')
  expect(screen.getByText('No ports or addresses.')).toBeInTheDocument()
})

test('a refused remove shows the server message', async () => {
  stubFetch({ 'POST /api/apps/radarr/remove': res({ code: 'has_dependents', message: 'required by: x' }, 409) })
  render(<RemoveDialog preview={preview} name="Radarr" onClose={vi.fn()} onStarted={vi.fn()} />)
  await userEvent.click(screen.getByRole('button', { name: 'Confirm remove' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('required by: x')
})
