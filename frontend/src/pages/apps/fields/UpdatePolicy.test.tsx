import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, test, vi } from 'vitest'
import { asProfile, type Profile } from './profile'
import { UpdatePolicy } from './UpdatePolicy'

const show = (value: Profile | null, stored: Profile | null = value, disabled = false) => {
  const onChange = vi.fn()
  render(<UpdatePolicy value={value} stored={stored} changed={value !== stored} disabled={disabled} onChange={onChange} />)
  return onChange
}

test('the switch is the Safe auto profile', async () => {
  const onChange = show('manual')
  const toggle = screen.getByRole('checkbox', { name: 'Automatic updates' })
  expect(toggle).not.toBeChecked()
  await userEvent.click(toggle)
  expect(onChange).toHaveBeenCalledWith('safe')
})

test('switching off goes back to the stored profile, else to Notify', async () => {
  const back = show('safe', 'pinned')
  await userEvent.click(screen.getByRole('checkbox', { name: 'Automatic updates' }))
  expect(back).toHaveBeenCalledWith('pinned')
})

test('an app that always was automatic goes to Notify', async () => {
  const onChange = show('safe')
  await userEvent.click(screen.getByRole('checkbox', { name: 'Automatic updates' }))
  expect(onChange).toHaveBeenCalledWith('notify')
})

test('an unknown profile can not be changed', () => {
  show(asProfile('something new'))
  expect(screen.getByRole('checkbox', { name: 'Automatic updates' })).toBeDisabled()
  for (const r of screen.getAllByRole('radio')) expect(r).toBeDisabled()
})

test('without an update check the profile is said to be unknown, and one can still be set', async () => {
  const onChange = vi.fn()
  render(<UpdatePolicy value={null} stored={null} changed={false} disabled={false} unchecked onChange={onChange} />)
  expect(screen.queryByRole('checkbox', { name: 'Automatic updates' })).toBeNull() // never shown as "off" when it is not known
  expect(screen.getByRole('group', { name: 'Automatic updates' })).toHaveTextContent('Not known')
  await userEvent.click(screen.getByRole('radio', { name: 'Notify' }))
  expect(onChange).toHaveBeenCalledWith('notify')
})
