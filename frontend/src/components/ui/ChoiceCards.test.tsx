import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, test, vi } from 'vitest'
import { ChoiceCards } from './ChoiceCards'
import { SettingRow } from './SettingRow'

const OPTIONS = [
  { value: 'ask', label: 'Ask first', help: 'You approve every update.' },
  { value: 'auto', label: 'Automatic' },
  { value: 'off', label: 'Off', disabled: true },
] as const

test('is one group of radios; each is named by its title and described by its help', async () => {
  const onChange = vi.fn()
  render(<ChoiceCards label="Updates" value="ask" options={OPTIONS} onChange={onChange} />)
  expect(screen.getByRole('radiogroup', { name: 'Updates' })).toBeInTheDocument()
  expect(screen.getByRole('radio', { name: 'Ask first' })).toBeChecked()
  expect(screen.getByRole('radio', { name: 'Ask first' })).toHaveAccessibleDescription('You approve every update.')
  expect(screen.getByRole('radio', { name: 'Off' })).toBeDisabled()
  await userEvent.click(screen.getByText('Automatic')) // the whole card is the target
  expect(onChange).toHaveBeenCalledWith('auto')
})

test('nothing is chosen for null, and disabled covers all', () => {
  render(<ChoiceCards label="Updates" value={null} options={OPTIONS} onChange={vi.fn()} disabled />)
  for (const r of screen.getAllByRole('radio')) { expect(r).not.toBeChecked(); expect(r).toBeDisabled() }
})

test('in a row the row names the group, once', () => {
  render(<SettingRow label="Updates" group wide><ChoiceCards value="ask" options={OPTIONS} onChange={vi.fn()} /></SettingRow>)
  expect(screen.getByRole('group', { name: 'Updates' })).toBeInTheDocument()
  expect(screen.queryByRole('radiogroup')).toBeNull()
})
