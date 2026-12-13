import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { res, stubFetch } from '../../../test/helpers'
import { renderAt } from '../../../test/render'
import { stepProps } from '../../../test/stepProps'
import { HardwareStep } from './HardwareStep'

beforeEach(() => { document.cookie = 'hull_csrf=tok' })
afterEach(() => vi.unstubAllGlobals())

const GIB = 1024 ** 3
const KEY = 'GET /api/system/hardware'
const disk = (name: string, total: number, free: number) => ({ name, path: `/srv/${name}`, total, used: total - free, free, percent: 0 })

test('a comfortable host shows its figures and raises no notes', async () => {
  stubFetch({ [KEY]: res({ cpu_count: 4, memory: { total: 8 * GIB, available: 6 * GIB }, disks: [disk('data', 100 * GIB, 50 * GIB)], gpu: true }) })
  renderAt(<HardwareStep {...stepProps()} />, '/setup')
  expect(await screen.findByText('CPU cores')).toBeInTheDocument()
  expect(screen.getByText('4')).toBeInTheDocument()
  expect(screen.getByText('8.0 GiB total, 6.0 GiB available')).toBeInTheDocument()
  expect(screen.getByText('Free space (data)')).toBeInTheDocument()
  expect(screen.getByText('50.0 GiB of 100.0 GiB')).toBeInTheDocument()
  expect(screen.getByText('GPU devices found')).toBeInTheDocument()
  expect(screen.queryByRole('note')).toBeNull()
})

test('a tight host says where it may be tight, and still continues', async () => {
  const p = stepProps()
  stubFetch({ [KEY]: res({ cpu_count: 2, memory: { total: 2 * GIB, available: 1 * GIB }, disks: [disk('data', 40 * GIB, 5 * GIB)], gpu: false }) })
  renderAt(<HardwareStep {...p} />, '/setup')
  const note = await screen.findByRole('note')
  expect(note).toHaveTextContent('2.0 GiB of memory')
  expect(note).toHaveTextContent('data: 5.0 GiB free')
  expect(note).toHaveTextContent('transcode on the CPU')
  await userEvent.click(screen.getByRole('button', { name: 'Continue' }))
  expect(p.onDone).toHaveBeenCalled()
})

test('a host that cannot tell says unknown, and a failed read is shown without blocking', async () => {
  stubFetch({ [KEY]: res({ code: 'internal', message: 'host figures unavailable' }, 500) })
  const p = stepProps()
  renderAt(<HardwareStep {...p} />, '/setup')
  expect(await screen.findByRole('alert')).toHaveTextContent('host figures unavailable')
  await userEvent.click(screen.getByRole('button', { name: 'Continue' }))
  expect(p.onDone).toHaveBeenCalled()
})

test('an unknown GPU is not reported as missing one', async () => {
  stubFetch({ [KEY]: res({ cpu_count: null, memory: null, disks: [], gpu: null }) })
  renderAt(<HardwareStep {...stepProps()} />, '/setup')
  await waitFor(() => expect(screen.getAllByText('unknown')).toHaveLength(3))
  expect(screen.queryByRole('note')).toBeNull()
})
