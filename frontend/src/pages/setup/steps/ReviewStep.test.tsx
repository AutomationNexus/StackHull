import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, afterEach, expect, test, vi } from 'vitest'
import { res, stubFetch } from '../../../test/helpers'
import { stepProps } from '../../../test/stepProps'
import { ReviewStep } from './ReviewStep'

beforeEach(() => {
  document.cookie = 'hull_csrf=tok'
})
afterEach(() => vi.unstubAllGlobals())

test('previews are merged into one dependency-ordered list, shown after the summaries', async () => {
  stubFetch({
    'POST /api/apps/heimdall/install/preview': res({ app: 'heimdall', installed: false, missing_requires: [], order: ['heimdall'] }),
    'POST /api/apps/radarr/install/preview': res({ app: 'radarr', installed: false, missing_requires: ['db'], order: ['db', 'radarr'] }),
  })
  const p = stepProps({ summaries: <p>Storage summary text</p> })
  p.shared.apps = ['heimdall', 'radarr']
  render(<ReviewStep {...p} />)
  const list = await screen.findByRole('list', { name: 'Install order' })
  expect(within(list).getAllByRole('listitem').map((li) => li.textContent)).toEqual(['heimdall', 'db', 'radarr'])
  expect(screen.getByText('Storage summary text')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Install' }))
  expect(p.shared.order).toEqual(['heimdall', 'db', 'radarr'])
  expect(p.onDone).toHaveBeenCalled()
})

test('with nothing selected it says so and still continues', async () => {
  render(<ReviewStep {...stepProps()} />)
  expect(screen.getByText(/No apps selected/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Install' }))
})

test('an unsaved recovery key is offered on the review step', async () => {
  stubFetch({
    'GET /api/backups/encryption': res({ encrypt: true, key_id: 'k1', recovery_key_saved: false }),
  })
  render(<ReviewStep {...stepProps()} />)
  expect(await screen.findByRole('region', { name: 'Save your recovery key' })).toBeInTheDocument()
})
