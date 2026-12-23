import { screen } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import { res, stubFetch } from '../../test/helpers'
import { renderAt } from '../../test/render'
import { RemoteAccessPage } from './RemoteAccessPage'

afterEach(() => vi.unstubAllGlobals())

test('the page has its title and shows the listener', async () => {
  stubFetch({
    'GET /api/settings/edge': res({ values: {}, read_only: [], read_only_reasons: {}, own_route: {} }),
    'GET /api/edge/remote-access': res({
      enabled: true, bind: '192.168.1.20', port: 9444, allow: ['192.168.1.1'], allow_public: false, hosts: ['hull.example.com'],
      bound: true, error: null, suggested_bind: '192.168.1.20', route_hints: [],
    }),
  })
  renderAt(<RemoteAccessPage />, '/settings/remote-access')
  expect(screen.getByRole('heading', { level: 1, name: 'Remote access' })).toBeInTheDocument()
  expect(await screen.findByText('Listening on 192.168.1.20:9444')).toBeInTheDocument()
})
