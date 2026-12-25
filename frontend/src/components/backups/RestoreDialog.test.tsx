/* restore previews before it applies, demands the key only when the set is encrypted, and never enables
   Apply on a failed checksum. The recovery key is cleared from the form once the job is accepted. */
import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import type { Schemas } from '../../api/client'
import { held, res, sent, sentCount, stubFetch } from '../../test/helpers'
import { RestoreDialog } from './RestoreDialog'

const set = (over: Record<string, unknown> = {}) => ({ id: 'daily', apps: ['sonarr', 'radarr'], started_at: '2026-01-02T03:04:05Z', ...over } as unknown as Schemas['BackupOut'])
const preview = (over: Record<string, unknown> = {}) => ({
  archive: 'sonarr.tar.zst', sha256_ok: true, size: 2048, free: 4096, encrypted: false, key_id: null,
  excluded: ['cache'], restarts: ['sonarr'], rotated_secrets: [], images_backup: {}, images_now: {}, warnings: [],
  ...over,
} as unknown as Schemas['RestorePreview'])

afterEach(() => vi.unstubAllGlobals())

test('Preview sends the chosen app, and Apply stays disabled until a good checksum', async () => {
  const f = stubFetch({ 'POST /api/backups/daily/restore/preview': res(preview()) })
  const onStarted = vi.fn()
  render(<RestoreDialog set={set()} onClose={vi.fn()} onStarted={onStarted} />)
  expect(screen.getByRole('heading', { name: 'Restore from daily' })).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
  expect(await screen.findByRole('region', { name: 'Restore preview' })).toBeInTheDocument()
  expect(screen.getByText('Archive sonarr.tar.zst: checksum ok, 2.0 KiB, 4.0 KiB free.')).toBeInTheDocument()
  expect(screen.getByText('Stored unencrypted; no recovery key is needed.')).toBeInTheDocument()
  const body = JSON.parse(String(sent(f, 'POST /api/backups/daily/restore/preview')?.body))
  expect(body).toEqual({ app: 'sonarr', recovery_key: null })
  expect(screen.getByRole('button', { name: 'Apply restore' })).toBeEnabled()
})

test.each([
  [['cache'], 'is lost, except in the excluded paths below. To keep it'],
  [[], 'is lost. To keep it'],
])('the preview says what Apply deletes: the app, the date of the copy, and what is lost (excluded: %j)', async (excluded, lost) => {
  stubFetch({ 'POST /api/backups/daily/restore/preview': res(preview({ excluded })) })
  render(<RestoreDialog set={set()} onClose={vi.fn()} onStarted={vi.fn()} />)
  expect(screen.queryByText(/^Applying replaces/)).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
  const warning = await screen.findByText(/^Applying replaces the config folder of sonarr/)
  expect(warning).toHaveTextContent('by the copy from 2026-01-02 03:04 UTC')
  expect(warning).toHaveTextContent('The folder as it is now is deleted: everything that changed since that copy')
  expect(warning).toHaveTextContent(lost)
  expect(warning).toHaveTextContent('run a backup first')
})

test('a failed checksum keeps Apply disabled no matter what the rest says', async () => {
  stubFetch({ 'POST /api/backups/daily/restore/preview': res(preview({ sha256_ok: false })) })
  render(<RestoreDialog set={set()} onClose={vi.fn()} onStarted={vi.fn()} />)
  fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
  expect(await screen.findByText(/checksum FAILED/)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Apply restore' })).toBeDisabled()
})

test('an encrypted set asks for its key, and Apply sends the key and reports the job', async () => {
  let previews = 0
  const f = stubFetch({
    'POST /api/backups/daily/restore/preview': () => (++previews === 1
      ? res({ code: 'conflict', message: 'key needed', detail: { encrypted: 'key_required' } }, 409)
      : res(preview({ encrypted: true, key_id: 'k1' }))),
    'POST /api/backups/daily/restore/apply': res({ job_id: 31 }),
  })
  const onStarted = vi.fn()
  render(<RestoreDialog set={set()} onClose={vi.fn()} onStarted={onStarted} />)

  fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
  // the first attempt needs the key
  expect(await screen.findByRole('alert')).toHaveTextContent('This set is encrypted: enter its recovery key.')
  const key = screen.getByLabelText('Recovery key')
  expect(screen.getByRole('button', { name: 'Preview' })).toBeDisabled()
  fireEvent.change(key, { target: { value: 'AAAA-BBBB' } })
  fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
  expect(await screen.findByText('Encrypted with backup key k1.')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Apply restore' }))
  await vi.waitFor(() => expect(onStarted).toHaveBeenCalledWith(31))
  expect(JSON.parse(String(sent(f, 'POST /api/backups/daily/restore/apply')?.body))).toEqual({ app: 'sonarr', recovery_key: 'AAAA-BBBB' })
  await vi.waitFor(() => expect(key).toHaveValue(''))
})

test('a wrong key says so and clears the field', async () => {
  let n = 0
  stubFetch({
    'POST /api/backups/daily/restore/preview': () => (++n === 1
      ? res({ code: 'conflict', message: 'key needed', detail: { encrypted: 'key_required' } }, 409)
      : res({ code: 'conflict', message: 'wrong', detail: { encrypted: 'wrong_key' } }, 409)),
  })
  render(<RestoreDialog set={set()} onClose={vi.fn()} onStarted={vi.fn()} />)
  fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
  const key = await screen.findByLabelText('Recovery key')
  fireEvent.change(key, { target: { value: 'WRONG' } })
  fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
  expect(await screen.findByText('That recovery key does not match this set.')).toBeInTheDocument()
  expect(key).toHaveValue('')
})

test('a running preview can be left, a restore that is being asked for can not', async () => {
  const [look, apply] = [held(res(preview())), held(res({ job_id: 5 }))]
  const f = stubFetch({ 'POST /api/backups/daily/restore/preview': look.route, 'POST /api/backups/daily/restore/apply': apply.route })
  const onStarted = vi.fn()
  render(<RestoreDialog set={set()} onClose={vi.fn()} onStarted={onStarted} />)
  fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
  expect(screen.getByRole('button', { name: 'Cancel' })).toBeEnabled()
  await vi.waitFor(() => expect(sentCount(f, 'POST /api/backups/daily/restore/preview')).toBe(1))
  await look.answer()
  fireEvent.click(screen.getByRole('button', { name: 'Apply restore' }))
  expect(screen.getByRole('button', { name: 'Cancel' })).toBeDisabled()
  await vi.waitFor(() => expect(sentCount(f, 'POST /api/backups/daily/restore/apply')).toBe(1))
  await apply.answer()
  expect(onStarted).toHaveBeenCalledWith(5)
})

test('the app can not change while a preview runs, and a preview counts only for the app it was made for', async () => {
  const look = held(res(preview()))
  const f = stubFetch({ 'POST /api/backups/daily/restore/preview': look.route, 'POST /api/backups/daily/restore/apply': res({ job_id: 5 }) })
  const onStarted = vi.fn()
  render(<RestoreDialog set={set()} onClose={vi.fn()} onStarted={onStarted} />)
  const app = screen.getByLabelText('App')
  fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
  await vi.waitFor(() => expect(sentCount(f, 'POST /api/backups/daily/restore/preview')).toBe(1))
  expect(app).toBeDisabled()
  fireEvent.change(app, { target: { value: 'radarr' } }) // a change that gets through all the same
  await look.answer()
  expect(app).toBeEnabled()
  expect(app).toHaveValue('radarr')
  expect(screen.queryByRole('region', { name: 'Restore preview' })).toBeNull()
  expect(screen.getByRole('button', { name: 'Apply restore' })).toBeDisabled()

  fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
  await vi.waitFor(() => expect(sentCount(f, 'POST /api/backups/daily/restore/preview')).toBe(2))
  await look.answer()
  fireEvent.click(screen.getByRole('button', { name: 'Apply restore' }))
  await vi.waitFor(() => expect(onStarted).toHaveBeenCalledWith(5))
  expect(JSON.parse(String(sent(f, 'POST /api/backups/daily/restore/apply')?.body)).app).toBe('radarr')
})

test('a preview of one set is not used for another', async () => {
  stubFetch({ 'POST /api/backups/daily/restore/preview': res(preview()) })
  const { rerender } = render(<RestoreDialog set={set()} onClose={vi.fn()} onStarted={vi.fn()} />)
  fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
  await screen.findByRole('region', { name: 'Restore preview' })
  rerender(<RestoreDialog set={set({ id: 'weekly' })} onClose={vi.fn()} onStarted={vi.fn()} />)
  expect(screen.queryByRole('region', { name: 'Restore preview' })).toBeNull()
  expect(screen.getByRole('button', { name: 'Apply restore' })).toBeDisabled()
})
