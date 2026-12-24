import { render, screen } from '@testing-library/react'
import { expect, test } from 'vitest'
import type { Schemas } from '../api/client'
import { InstallFacts } from './InstallFacts'
import type { AppFolder } from './storage/AppFolders'

const folder = (over: Partial<AppFolder>): AppFolder => ({
  container: 'main', target: '/config', source: '/opt/hull/radarr', kind: 'config', read_only: false, origin: 'default', ...over,
} as AppFolder)
const link = (consumer: string, provider: string, mode: string) => ({ consumer, provider, capability: 'x', direction: 'consumes', mode })

function show(over: Partial<Parameters<typeof InstallFacts>[0]> = {}, preview: Record<string, unknown> = {}) {
  render(<InstallFacts
    preview={{ app: 'radarr', missing_requires: [], will_connect_to: [], ...preview } as unknown as Schemas['InstallPreview']}
    exposure="domain" url="https://radarr.example.com" authMode="sso" login="" folders={[]} bypassPaths={[]} {...over} />)
  return screen.getByRole('list', { name: 'At a glance' })
}

test('says the address, who stands at the door, the files, what comes with it and what it connects to', () => {
  const list = show({ folders: [folder({}), folder({ kind: 'data', target: '/data', source: '/srv/data' })] }, {
    missing_requires: ['db', 'cache'], will_connect_to: [link('radarr', 'prowlarr', 'auto'), link('seerr', 'radarr', 'auto')],
  })
  expect(screen.getByText('https://radarr.example.com')).toBeInTheDocument()
  expect(screen.getByText('Behind the StackHull sign-in')).toBeInTheDocument()
  expect(screen.getByText('Settings in /opt/hull/radarr, uses 1 more folder')).toBeInTheDocument()
  expect(screen.getByText('Also installs db and cache')).toBeInTheDocument()
  expect(screen.getByText('Connects to prowlarr and seerr')).toBeInTheDocument()
  expect(list).toHaveTextContent('StackHull sets this up for you.')
})

test('a LAN port never claims the StackHull sign-in', () => {
  const list = show({ exposure: 'lan', url: '' })
  expect(screen.getByText('On a port of this host')).toBeInTheDocument()
  expect(screen.getByText('No StackHull sign-in on a LAN port')).toBeInTheDocument()
  expect(list).not.toHaveTextContent('Behind the StackHull sign-in')
})

test('an app with no address says so and has no login row', () => {
  const list = show({ exposure: 'internal', url: '' })
  expect(screen.getByText('No address of its own')).toBeInTheDocument()
  expect(list.querySelectorAll('li')).toHaveLength(1)
})

test('the login note of the app wins, with the paths that skip the sign-in', () => {
  show({ login: 'Uses its own login', bypassPaths: ['/hook'] })
  expect(screen.getByText('Uses its own login')).toBeInTheDocument()
  expect(screen.getByText('Without StackHull login: /hook')).toBeInTheDocument()
  expect(screen.queryByText('Behind the StackHull sign-in')).toBeNull()
})

test('a manual link and a folder with no source are not presented as done', () => {
  const list = show({ folders: [folder({ kind: 'data', source: null })] }, { will_connect_to: [link('radarr', 'plex', 'manual')] })
  expect(list).toHaveTextContent('A folder is not set yet: see Details')
  expect(list).toHaveTextContent('Some of it is a step you do by hand: see Details.')
  expect(list).not.toHaveTextContent('StackHull sets this up for you.')
})

test('an exposure this build does not know is left out, not guessed', () => {
  expect(show({ exposure: 'constructor', url: '', authMode: 'other' }).querySelectorAll('li')).toHaveLength(0)
})
