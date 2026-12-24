import { screen } from '@testing-library/react'
import { act } from 'react'
import { afterEach, expect, test, vi } from 'vitest'
import { res, stubFetch } from '../test/helpers'
import { renderAt } from '../test/render'
import { useFleetHub } from './useFleetHub'

afterEach(() => vi.unstubAllGlobals())
const Probe = () => <p>{useFleetHub() ? 'hub' : 'no hub'}</p>
const URL = 'GET /api/settings/federation'

test('true for the hub role', async () => {
  stubFetch({ [URL]: res({ values: { role: 'hub' } }) })
  renderAt(<Probe />, '/')
  expect(await screen.findByText('hub')).toBeInTheDocument()
})

test.each([['a member', res({ values: { role: 'member' } })], ['a failure', res({ code: 'internal', message: 'down' }, 500)]])('false for %s', async (_, answer) => {
  stubFetch({ [URL]: answer })
  renderAt(<Probe />, '/')
  await act(async () => { for (let i = 0; i < 8; i++) await Promise.resolve() })
  expect(screen.getByText('no hub')).toBeInTheDocument()
})
