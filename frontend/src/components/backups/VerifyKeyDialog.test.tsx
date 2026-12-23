import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import { res, stubFetch } from '../../test/helpers'
import { VerifyKeyDialog } from './VerifyKeyDialog'

afterEach(() => vi.unstubAllGlobals())

test('a wrong key says so and is cleared; the right one starts the job', async () => {
  let n = 0
  stubFetch({
    'POST /api/backups/daily/verify': () => (++n === 1
      ? res({ code: 'conflict', message: 'locked', detail: { encrypted: 'wrong_key' } }, 409) : res({ job_id: 6 }, 202)),
  })
  const onStarted = vi.fn()
  render(<VerifyKeyDialog setId="daily" onStarted={onStarted} onCancel={vi.fn()} />)
  const key = screen.getByLabelText('Recovery key')
  expect(screen.getByRole('button', { name: 'Verify' })).toBeDisabled()
  fireEvent.change(key, { target: { value: 'WRONG' } })
  fireEvent.click(screen.getByRole('button', { name: 'Verify' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('That recovery key does not match this set.')
  expect(key).toHaveValue('')
  fireEvent.change(key, { target: { value: 'RIGHT' } })
  fireEvent.click(screen.getByRole('button', { name: 'Verify' }))
  await vi.waitFor(() => expect(onStarted).toHaveBeenCalledWith(6))
})

test('a malformed key shows the message of the field', async () => {
  stubFetch({
    'POST /api/backups/daily/verify': res({ code: 'validation_error', message: 'invalid', detail: { errors: [{ loc: ['recovery_key'], msg: 'not a recovery key', type: 'value_error' }] } }, 422),
  })
  render(<VerifyKeyDialog setId="daily" onStarted={vi.fn()} onCancel={vi.fn()} />)
  fireEvent.change(screen.getByLabelText('Recovery key'), { target: { value: 'bad' } })
  fireEvent.click(screen.getByRole('button', { name: 'Verify' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('not a recovery key')
})
