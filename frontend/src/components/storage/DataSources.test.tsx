import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, test, vi } from 'vitest'
import type { Schemas } from '../../api/client'
import { res, sent, sentCount, stubFetch } from '../../test/helpers'
import { DataSources } from './DataSources'

type Paths = Schemas['PathsSettingsResponse']
type Mounts = Schemas['PathsSettings']['mounts']

afterEach(() => vi.unstubAllGlobals())

const ROOT: Schemas['MountRequirement'] = { policy: 'required_external', identity: { fstype: 'nfs4' } }

const paths = (mounts: Mounts = {}): Paths => ({
  values: { config_root: '/srv/hull/config', data_root: '/srv/hull/data', backup_target: null, virtual_library: false, virtual_ready_tag: false, virtual_ready_collection: '', virtual_ready_daily: 5, mounts },
  read_only: [],
  read_only_reasons: {},
  own_route: {},
})

function open(mounts: Mounts = {}) {
  const onSaved = vi.fn()
  render(<DataSources paths={paths(mounts)} onSaved={onSaved} />)
  return onSaved
}

const body = (f: ReturnType<typeof stubFetch>) => JSON.parse(String(sent(f, 'PUT /api/settings/paths')?.body))

test('lists only app binds, with the source, policy and identity or sentinel', () => {
  open({
    data_root: ROOT,
    'app:immich:main:/homeserver/data': {
      policy: 'required_external',
      identity: { fstype: 'nfs4', source: 'nas.example.com:/export' },
      path: '/mnt/immich',
    },
    'app:plex:main:/transcode': { policy: 'optional_external', sentinel: 'Plex Media Server' },
  })
  const list = screen.getByRole('list', { name: 'App data sources' })
  expect(within(list).getAllByRole('listitem')).toHaveLength(2)
  expect(list).toHaveTextContent('immich')
  expect(list).toHaveTextContent('main')
  expect(list).toHaveTextContent('/homeserver/data')
  expect(list).toHaveTextContent('/mnt/immich')
  expect(list).toHaveTextContent('required')
  expect(list).toHaveTextContent('nfs4')
  expect(list).toHaveTextContent('nas.example.com:/export')
  expect(list).toHaveTextContent('optional')
  expect(list).toHaveTextContent('Plex Media Server')
  expect(list).not.toHaveTextContent('data_root')
})

test('add merges the full map, defaults the container and omits blank optionals', async () => {
  const f = stubFetch({ 'PUT /api/settings/paths': res({}) })
  const onSaved = open({ data_root: ROOT })
  await userEvent.click(screen.getByRole('button', { name: 'Add data source' }))
  expect(screen.getByLabelText('Container')).toHaveValue('main')
  await userEvent.type(screen.getByLabelText('App'), 'sonarr')
  await userEvent.type(screen.getByLabelText('Target directory'), '/tv')
  await userEvent.type(screen.getByLabelText('Source path on this host'), '/mnt/tv')
  await userEvent.click(screen.getByRole('button', { name: 'Save data source' }))
  await vi.waitFor(() => expect(onSaved).toHaveBeenCalledTimes(1))
  expect(body(f)).toEqual({
    mounts: {
      data_root: { policy: 'required_external', identity: { fstype: 'nfs4' } },
      'app:sonarr:main:/tv': { policy: 'optional_external', path: '/mnt/tv' },
    },
  })
})

test('editing a bind replaces its key in the same PUT', async () => {
  const f = stubFetch({ 'PUT /api/settings/paths': res({}) })
  const onSaved = open({
    data_root: ROOT,
    'app:sonarr:main:/tv': { policy: 'optional_external', path: '/mnt/tv', identity: { fstype: 'cifs', major_minor: '0:47' } },
  })
  await userEvent.click(screen.getByRole('button', { name: 'Edit sonarr /tv' }))
  const target = screen.getByLabelText('Target directory')
  expect(target).toHaveValue('/tv')
  await userEvent.clear(target)
  await userEvent.type(target, '/media/tv')
  await userEvent.click(screen.getByRole('button', { name: 'Save data source' }))
  await vi.waitFor(() => expect(onSaved).toHaveBeenCalledTimes(1))
  const mounts = body(f).mounts as Mounts
  expect(mounts).not.toHaveProperty('app:sonarr:main:/tv')
  expect(mounts).toEqual({
    data_root: { policy: 'required_external', identity: { fstype: 'nfs4' } },
    'app:sonarr:main:/media/tv': { policy: 'optional_external', path: '/mnt/tv', identity: { fstype: 'cifs', major_minor: '0:47' } },
  })
})

test('editing a config bind does not force a source path', async () => {
  const f = stubFetch({ 'PUT /api/settings/paths': res({}) })
  const onSaved = open({ 'app:plex:main:/transcode': { policy: 'optional_external', sentinel: 'Plex Media Server' } })
  await userEvent.click(screen.getByRole('button', { name: 'Edit plex /transcode' }))
  expect(screen.getByLabelText('Source path on this host')).not.toBeRequired()
  const sentinel = screen.getByLabelText('Sentinel')
  await userEvent.clear(sentinel)
  await userEvent.type(sentinel, 'cache')
  await userEvent.click(screen.getByRole('button', { name: 'Save data source' }))
  await vi.waitFor(() => expect(onSaved).toHaveBeenCalledTimes(1))
  expect(body(f)).toEqual({
    mounts: { 'app:plex:main:/transcode': { policy: 'optional_external', sentinel: 'cache' } },
  })
})

test('remove asks first, then sends the map without the key', async () => {
  const f = stubFetch({ 'PUT /api/settings/paths': res({}) })
  const onSaved = open({
    data_root: ROOT,
    'app:sonarr:main:/tv': { policy: 'optional_external', path: '/mnt/tv' },
  })
  await userEvent.click(screen.getByRole('button', { name: 'Remove sonarr /tv' }))
  const ask = screen.getByRole('dialog', { name: 'Remove sonarr /tv?' })
  expect(sentCount(f, 'PUT /api/settings/paths')).toBe(0)
  await userEvent.click(within(ask).getByRole('button', { name: 'Remove data source' }))
  await vi.waitFor(() => expect(onSaved).toHaveBeenCalledTimes(1))
  expect(body(f)).toEqual({ mounts: { data_root: ROOT } })
})

test('a read-only refusal is shown in the alert', async () => {
  stubFetch({
    'PUT /api/settings/paths': res({
      code: 'read_only',
      message: "paths: mounts can't change now",
      detail: { fields: ['mounts'] },
    }, 409),
  })
  const onSaved = open({ 'app:sonarr:main:/tv': { policy: 'optional_external', path: '/mnt/tv' } })
  await userEvent.click(screen.getByRole('button', { name: 'Remove sonarr /tv' }))
  await userEvent.click(screen.getByRole('button', { name: 'Remove data source' }))
  expect(await screen.findByRole('alert')).toHaveTextContent("paths: mounts can't change now")
  expect(onSaved).not.toHaveBeenCalled()
})

test('adding a bind for an installed app shows the server message and stays open', async () => {
  stubFetch({
    'PUT /api/settings/paths': res({
      code: 'read_only',
      message: "paths: mounts can't change now",
      detail: { fields: ['mounts'] },
    }, 409),
  })
  const onSaved = open()
  await userEvent.click(screen.getByRole('button', { name: 'Add data source' }))
  await userEvent.type(screen.getByLabelText('App'), 'sonarr')
  await userEvent.type(screen.getByLabelText('Target directory'), '/tv')
  await userEvent.type(screen.getByLabelText('Source path on this host'), '/mnt/tv')
  await userEvent.click(screen.getByRole('button', { name: 'Save data source' }))
  expect(await screen.findByRole('alert')).toHaveTextContent("paths: mounts can't change now")
  expect(onSaved).not.toHaveBeenCalled()
  expect(screen.getByRole('form', { name: 'Add data source' })).toBeInTheDocument()
})

test('a validation error under mounts is shown in the form alert', async () => {
  stubFetch({
    'PUT /api/settings/paths': res({
      code: 'validation_error',
      message: 'invalid paths settings',
      detail: { errors: [{ loc: ['mounts', 'app:sonarr:main:/tv', 'path'], msg: 'must be an absolute POSIX path', type: 'value_error' }] },
    }, 422),
  })
  open()
  await userEvent.click(screen.getByRole('button', { name: 'Add data source' }))
  await userEvent.type(screen.getByLabelText('App'), 'sonarr')
  await userEvent.type(screen.getByLabelText('Target directory'), '/tv')
  await userEvent.type(screen.getByLabelText('Source path on this host'), 'tv')
  await userEvent.click(screen.getByRole('button', { name: 'Save data source' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('must be an absolute POSIX path')
  expect(screen.queryByText('invalid paths settings')).toBeNull()
})

test('a group-level validation error is shown in the alert', async () => {
  stubFetch({
    'PUT /api/settings/paths': res({
      code: 'validation_error',
      message: 'invalid paths settings',
      detail: { errors: [{ loc: [], msg: "mounts: 'data_root' is not a declared path", type: 'value_error' }] },
    }, 422),
  })
  open()
  await userEvent.click(screen.getByRole('button', { name: 'Add data source' }))
  await userEvent.type(screen.getByLabelText('App'), 'sonarr')
  await userEvent.type(screen.getByLabelText('Target directory'), '/tv')
  await userEvent.type(screen.getByLabelText('Source path on this host'), '/mnt/tv')
  await userEvent.click(screen.getByRole('button', { name: 'Save data source' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('invalid paths settings')
})

// The API refuses a change to a bind of an installed app, so the row says so instead of offering it.
test('the source of an installed app has no Edit or Remove; the others keep theirs', async () => {
  stubFetch({ 'GET /api/apps': res({ apps: [{ id: 'sonarr', installed: true }, { id: 'plex', installed: false }] }) })
  open({
    'app:sonarr:main:/tv': { policy: 'optional_external', path: '/mnt/tv' },
    'app:plex:main:/transcode': { policy: 'optional_external' },
  })
  expect(await screen.findByText(/App is installed/)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Edit sonarr /tv' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Remove sonarr /tv' })).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Edit plex /transcode' })).toBeInTheDocument()
})

test('a required source sends its identity; Cancel and Keep send nothing', async () => {
  const f = stubFetch({ 'PUT /api/settings/paths': res({}) })
  const onSaved = open({ 'app:sonarr:main:/tv': { policy: 'optional_external', path: '/mnt/tv' } })
  await userEvent.click(screen.getByRole('button', { name: 'Remove sonarr /tv' }))
  await userEvent.click(screen.getByRole('button', { name: 'Keep' }))
  await userEvent.click(screen.getByRole('button', { name: 'Edit sonarr /tv' }))
  await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
  expect(sentCount(f, 'PUT /api/settings/paths')).toBe(0)
  await userEvent.click(screen.getByRole('button', { name: 'Edit sonarr /tv' }))
  await userEvent.selectOptions(screen.getByLabelText('Policy'), 'required_external')
  await userEvent.type(screen.getByLabelText('Filesystem type'), 'nfs4')
  await userEvent.type(screen.getByLabelText('Device numbers'), '0:47')
  await userEvent.type(screen.getByLabelText('Mounted source'), 'nas.example.com:/export')
  await userEvent.type(screen.getByLabelText('Root inside the source'), '/')
  await userEvent.click(screen.getByRole('button', { name: 'Save data source' }))
  await vi.waitFor(() => expect(onSaved).toHaveBeenCalledTimes(1))
  expect(body(f)).toEqual({ mounts: { 'app:sonarr:main:/tv': {
    policy: 'required_external', path: '/mnt/tv',
    identity: { fstype: 'nfs4', major_minor: '0:47', source: 'nas.example.com:/export', root: '/' },
  } } })
})

test('a required source without any identity is stopped here, and says what the policy does', async () => {
  const f = stubFetch({ 'PUT /api/settings/paths': res({}) })
  const onSaved = open({ 'app:sonarr:main:/tv': { policy: 'optional_external', path: '/mnt/tv' } })
  await userEvent.click(screen.getByRole('button', { name: 'Edit sonarr /tv' }))
  expect(screen.getByText(/the app does not install or start while the mount is missing/)).toBeInTheDocument()
  await userEvent.selectOptions(screen.getByLabelText('Policy'), 'required_external')
  await userEvent.click(screen.getByRole('button', { name: 'Save data source' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('A required source needs at least one field under Mount identity')
  expect(sentCount(f, 'PUT /api/settings/paths')).toBe(0)
  await userEvent.type(screen.getByLabelText('Filesystem type'), 'nfs4')
  await userEvent.click(screen.getByRole('button', { name: 'Save data source' }))
  await vi.waitFor(() => expect(onSaved).toHaveBeenCalledTimes(1))
})
