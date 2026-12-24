/* one channel row: its last send in words, its events, the enable switch and its buttons;
   every action is reported to the parent, nothing is optimistic. */
import { fireEvent, render, screen } from '@testing-library/react'
import { expect, test, vi } from 'vitest'
import type { Schemas } from '../../api/client'
import { ChannelRow } from './ChannelRow'

const channel = (over: Record<string, unknown> = {}) => ({
  id: 'alerts', kind: 'ntfy', enabled: true, events: ['job.failed'], last_result: null, config: {}, secrets: {}, ...over,
} as unknown as Schemas['ChannelOut'])
const props = (over: Partial<Parameters<typeof ChannelRow>[0]> = {}) => ({
  channel: channel(), onFlip: vi.fn(), onEdit: vi.fn(), onTest: vi.fn(), onDelete: vi.fn(), ...over,
})

test('a channel never sent says so, with its events and every action', () => {
  const p = props()
  render(<ChannelRow {...p} />)
  expect(screen.getByText('never sent')).toBeInTheDocument()
  expect(screen.getByText('Events: job.failed')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('checkbox', { name: 'Enabled alerts' }))
  expect(p.onFlip).toHaveBeenCalledTimes(1)
  fireEvent.click(screen.getByRole('button', { name: 'Edit alerts' }))
  fireEvent.click(screen.getByRole('button', { name: 'Test alerts' }))
  fireEvent.click(screen.getByRole('button', { name: 'Delete alerts' }))
  expect(p.onEdit).toHaveBeenCalledTimes(1)
  expect(p.onTest).toHaveBeenCalledTimes(1)
  expect(p.onDelete).toHaveBeenCalledTimes(1)
})

test('a failed send is named with its error class and HTTP status', () => {
  render(<ChannelRow {...props({ channel: channel({ last_result: { ok: false, error_class: 'auth', status: 401, ts: 't' } }) })} />)
  expect(screen.getByText('failed: auth (401)')).toBeInTheDocument()
})

test('the last good send reads as how long ago it was', () => {
  const ts = new Date(Date.now() - 5 * 60_000).toISOString()
  render(<ChannelRow {...props({ channel: channel({ last_result: { ok: true, error_class: null, status: 200, ts } }) })} />)
  expect(screen.getByText('ok')).toHaveAttribute('data-tone', 'ok')
  expect(screen.getByText('5 min ago')).toHaveAttribute('datetime', ts)
})

test('a Test verdict is shown with its own tone, and no events is said in words', () => {
  render(<ChannelRow {...props({ channel: channel({ events: [] }), result: { text: 'Test failed: timeout', failed: true } })} />)
  expect(screen.getByText('No events chosen')).toBeInTheDocument()
  expect(screen.getByRole('status')).toHaveTextContent('Test failed: timeout')
  expect(screen.getByRole('status')).toHaveAttribute('data-tone', 'fail')
})
