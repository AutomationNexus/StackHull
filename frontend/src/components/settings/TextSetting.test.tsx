import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, test, vi } from 'vitest'
import { TextSetting } from './TextSetting'

test('an open setting is an input with its help, and a change reports the new value', async () => {
  const onChange = vi.fn()
  render(<TextSetting label="Time zone" value="" help="Used by every app." onChange={onChange} />)
  const input = screen.getByRole('textbox', { name: 'Time zone' })
  expect(input).toHaveAccessibleDescription('Used by every app.')
  await userEvent.type(input, 'x')
  expect(onChange).toHaveBeenCalledWith('x')
})

test('a locked setting is text with the reason, not an input', () => {
  render(<TextSetting label="Config folder" value="/srv/example" reason="Apps are installed." help="Not shown." onChange={() => {}} />)
  const group = screen.getByRole('group', { name: 'Config folder' })
  expect(group).toHaveTextContent('/srv/example (locked)')
  expect(group).toHaveAccessibleDescription('Apps are installed.')
  expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
  expect(screen.queryByText('Not shown.')).not.toBeInTheDocument()
})

test('a locked value carries its unit, and an empty one says so', () => {
  const { rerender } = render(<TextSetting label="Timeout" value="300" unit="seconds" reason="Fixed." onChange={() => {}} />)
  expect(screen.getByRole('group', { name: 'Timeout' })).toHaveTextContent('300 seconds')
  rerender(<TextSetting label="Timeout" value="" unit="seconds" reason="Fixed." onChange={() => {}} />)
  expect(screen.getByRole('group', { name: 'Timeout' })).toHaveTextContent('not set')
})
