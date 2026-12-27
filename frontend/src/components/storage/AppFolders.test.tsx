import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { expect, test } from 'vitest'
import { AppFolders, type AppFolder } from './AppFolders'

const folder = (over: Partial<AppFolder> = {}): AppFolder => ({
  container: 'main', target: '/config', source: '/srv/config/App', kind: 'config', read_only: false, origin: 'default', ...over,
})
const show = (folders: AppFolder[], installed = true, custom = false) =>
  render(<AppFolders folders={folders} installed={installed} custom={custom} />, { wrapper: MemoryRouter })

test('groups the folders by kind and says where each one appears in the containers', () => {
  show([
    folder(),
    folder({ container: 'postgres', target: '/var/lib/postgresql', source: '/srv/config/App/postgres' }),
    folder({ kind: 'data', target: '/homeserver/data', source: '/srv/data', read_only: true }),
  ])
  expect(screen.getAllByRole('term').map((t) => t.textContent)).toEqual(['Config', 'Data'])
  const rows = screen.getAllByRole('listitem').map((r) => r.textContent)
  expect(rows).toEqual([
    '/srv/config/Appseen as /config',
    '/srv/config/App/postgresseen as /var/lib/postgresql in postgres',
    '/srv/dataseen as /homeserver/data, read-only',
  ])
  expect(screen.getByText(/stay as they are while the app is installed/)).toBeInTheDocument()
})

test('marks a declared source, a migrated folder and a declaration with no folder', () => {
  show([
    folder({ origin: 'migrated' }),
    folder({ kind: 'data', target: '/homeserver/data', source: '/mnt/own', origin: 'declared' }),
    folder({ kind: 'data', target: '/other', source: null, origin: 'declared' }),
  ])
  expect(screen.getByText('set by migration')).toBeInTheDocument()
  expect(screen.getAllByText('own data source')).toHaveLength(2)
  expect(screen.getByText('no folder set')).toBeInTheDocument()
})

test('before an install only an app with data is told it can have its own data source', () => {
  const { unmount } = show([folder(), folder({ kind: 'data', target: '/homeserver/data', source: '/srv/data' })], false)
  expect(screen.getByText(/add an app data source/)).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'Settings, Storage' })).toHaveAttribute('href', '/settings/storage')
  unmount()
  show([folder()], false)
  expect(screen.queryByText(/data source/)).toBeNull()
  expect(screen.getByText(/under the config root/)).toBeInTheDocument()
})

test('a custom app points to its definition, and an app with no folders says so', () => {
  const { unmount } = show([folder({ kind: 'host', target: '/media', source: '/mnt/media' })], true, true)
  expect(screen.getByText(/own definition sets its mounts/)).toBeInTheDocument()
  unmount()
  show([])
  expect(screen.getByText('This app uses none of your folders.')).toBeInTheDocument()
  expect(screen.queryByRole('link')).toBeNull()
})

test('a player with no virtual media folder is fine, a streaming app is not', () => {
  const { unmount } = show([folder({ kind: 'virtual', target: '/virtual', source: null, read_only: true })])
  expect(screen.getByText('not set, not used')).toBeInTheDocument()
  expect(screen.getByText(/Only the virtual media folder can change/)).toBeInTheDocument()
  unmount()
  show([folder({ kind: 'virtual', target: '/virtual', source: null })])
  expect(screen.getByText('no folder set')).toBeInTheDocument()
})
