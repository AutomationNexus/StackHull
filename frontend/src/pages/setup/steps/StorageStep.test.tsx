import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, test, vi } from 'vitest'
import { res, sent, stubFetch } from '../../../test/helpers'
import { check, stepProps } from '../../../test/stepProps'
import { StorageStep } from './StorageStep'

afterEach(() => vi.unstubAllGlobals())

const defaults = { config_root: '/srv/hull/config', data_root: '/srv/hull/data' }
const ownership = check('storage.ownership', 'warn', {
  data: { roots: { '/srv/hull/data': { entries: 40, wrong: 7, samples: [] } } },
})
const answer = (...checks: unknown[]) => res({ checks, defaults, ula_warning: null })
const KEY = 'POST /api/system/setup/preflight'
const csrf = () => { document.cookie = 'hull_csrf=tok' }

test('prefills the roots from the preflight and shows the hardlink badge only when both are ok', async () => {
  csrf()
  const f = stubFetch({ [KEY]: answer(check('storage.same_device'), check('storage.hardlink')) })
  render(<StorageStep {...stepProps()} />)
  expect(await screen.findByText('Hardlinks: OK')).toBeInTheDocument()
  expect(screen.getByLabelText('Data root')).toHaveValue('/srv/hull/data')
  expect(sent(f, KEY)?.headers['X-CSRF-Token']).toBe('tok')
})

test('the badge is not OK when a hardlink check is missing from the answer', async () => {
  csrf()
  stubFetch({ [KEY]: answer(check('storage.hardlink')) })
  render(<StorageStep {...stepProps()} />)
  expect(await screen.findByText('Hardlinks: not checked')).toBeInTheDocument()
  expect(screen.queryByText('Hardlinks: OK')).toBeNull()
})

test('a hardlink failure shows its hint and blocks Continue until the override is ticked', async () => {
  csrf()
  stubFetch({ [KEY]: answer(check('storage.same_device'), check('storage.hardlink', 'fail', { hint: 'use one filesystem' })) })
  const p = stepProps()
  render(<StorageStep {...p} />)
  expect(await screen.findByText('use one filesystem', { selector: 'p' })).toBeInTheDocument()
  expect(screen.queryByText('Hardlinks: OK')).toBeNull()
  expect(screen.getByRole('button', { name: 'Continue' })).toBeDisabled()
  await userEvent.click(screen.getByLabelText('Continue without hardlinks (imports will copy)'))
  await userEvent.click(screen.getByRole('button', { name: 'Continue' }))
  expect(p.onDone).toHaveBeenCalled()
})

test('the ownership counts show, and the fix is chosen only when ticked', async () => {
  csrf()
  stubFetch({ [KEY]: answer(check('storage.same_device'), check('storage.hardlink'), ownership) })
  const p = stepProps()
  render(<StorageStep {...p} />)
  expect(await screen.findByText('Ownership: 7 of 40 entries sampled have the wrong owner.')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Continue' }))
  expect(p.shared.fix).toBe(false)
  expect(p.shared.values).toMatchObject(defaults)
})

test('ticking the fix sets it for the apply job', async () => {
  csrf()
  stubFetch({ [KEY]: answer(check('storage.hardlink'), ownership) })
  const p = stepProps()
  render(<StorageStep {...p} />)
  await userEvent.click(await screen.findByLabelText('Fix ownership during setup'))
  await userEvent.click(screen.getByRole('button', { name: 'Continue' }))
  expect(p.shared.fix).toBe(true)
})

test('in the wizard the "run hull setup" remedy reads that the folders are created at Install', async () => {
  csrf()
  const skipped = { status: 'warn', summary: 'skipped: the data layout does not exist yet', hint: 'run hull setup' }
  stubFetch({ [KEY]: answer(check('storage.same_device', 'warn', skipped), check('storage.hardlink', 'warn', skipped)) })
  render(<StorageStep {...stepProps()} />)
  expect(await screen.findByText('the folders are created at Install', { selector: 'p' })).toBeInTheDocument()
  expect(document.body).not.toHaveTextContent('run hull setup')
})
