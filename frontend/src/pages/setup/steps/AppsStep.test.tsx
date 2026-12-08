import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, test, vi } from 'vitest'
import { res, stubFetch } from '../../../test/helpers'
import { stepProps } from '../../../test/stepProps'
import { AppsStep } from './AppsStep'

afterEach(() => vi.unstubAllGlobals())

const app = (id: string, group: string) => ({ id, name: id, group, installed: false, state: 'absent' })

test('apps are grouped, builtin is hidden, and the picks are kept', async () => {
  stubFetch({
    'GET /api/apps?installed=false': res({ apps: [app('heimdall', 'manage'), app('traefik', 'builtin'), app('radarr', 'media')] }),
  })
  const p = stepProps()
  render(<AppsStep {...p} />)
  const dash = await screen.findByRole('group', { name: 'manage' })
  expect(screen.getByRole('group', { name: 'media' })).toBeInTheDocument()
  expect(screen.queryByRole('group', { name: 'builtin' })).toBeNull()
  await userEvent.click(within(dash).getByLabelText('heimdall'))
  await userEvent.click(screen.getByRole('button', { name: 'Continue' }))
  expect(p.shared.apps).toEqual(['heimdall'])
})

test('an empty selection is allowed', async () => {
  stubFetch({ 'GET /api/apps?installed=false': res({ apps: [] }) })
  const p = stepProps()
  render(<AppsStep {...p} />)
  await userEvent.click(screen.getByRole('button', { name: 'Continue' }))
  expect(p.onDone).toHaveBeenCalled()
  expect(p.shared.apps).toEqual([])
})
