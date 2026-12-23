import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, test, vi } from 'vitest'
import { Input, Toggle } from './Field'
import { SettingRow } from './SettingRow'

test('the label, the help and the error belong to the control, and the id is the target of a link', () => {
  render(<SettingRow label="Time zone" id="timezone" help="Used by every app." error="Unknown zone."><Input defaultValue="Mars" /></SettingRow>)
  const input = screen.getByRole('textbox', { name: 'Time zone' })
  expect(input).toHaveAttribute('id', 'timezone')
  expect(input).toHaveAccessibleDescription('Used by every app. Unknown zone.')
  expect(input).toBeInvalid()
  expect(screen.getByRole('alert')).toHaveTextContent('Unknown zone.')
})

test('the marker shows an edit that is not saved yet', () => {
  const { rerender } = render(<SettingRow label="Port"><Input /></SettingRow>)
  expect(screen.queryByText('Changed')).toBeNull()
  rerender(<SettingRow label="Port" changed><Input /></SettingRow>)
  expect(screen.getByText('Changed')).toBeInTheDocument()
})

test('the reset button is there only while the value differs from the default', async () => {
  const onReset = vi.fn()
  const reset = () => screen.queryByRole('button', { name: 'Reset Port to default' })
  const { rerender } = render(<SettingRow label="Port" isDefault onReset={onReset}><Input /></SettingRow>)
  expect(reset()).toBeNull()
  rerender(<SettingRow label="Port" onReset={onReset}><Input /></SettingRow>)
  expect(reset()).toBeNull() // no default known: nothing to go back to
  rerender(<SettingRow label="Port" isDefault={false} onReset={onReset}><Input /></SettingRow>)
  await userEvent.click(reset()!)
  expect(onReset).toHaveBeenCalledTimes(1)
})

test('a row with several controls is a named group', () => {
  render(<SettingRow label="Days" id="days" group help="Pick any."><Toggle label="Monday" /><Toggle label="Tuesday" /></SettingRow>)
  const group = screen.getByRole('group', { name: 'Days' })
  expect(group).toHaveAttribute('id', 'days')
  expect(group).toHaveAccessibleDescription('Pick any.')
  expect(within(group).getByRole('checkbox', { name: 'Monday' })).toBeInTheDocument()
})

test('a switch without a text of its own takes the name of the row', () => {
  render(<SettingRow label="Send news" help="Once a week."><Toggle /></SettingRow>)
  expect(screen.getByRole('checkbox', { name: 'Send news' })).toHaveAccessibleDescription('Once a week.')
})
