import { render, screen } from '@testing-library/react'
import { expect, test } from 'vitest'
import { LockedValue } from './LockedValue'
import { SettingRow } from './SettingRow'

test('reads as text with the word locked, not as a control', () => {
  render(<SettingRow label="Data root" help="Apps are installed." group locked><LockedValue>/srv/data</LockedValue></SettingRow>)
  const group = screen.getByRole('group', { name: 'Data root' })
  expect(group).toHaveTextContent('/srv/data (locked)')
  expect(group).toHaveAccessibleDescription('Apps are installed.')
  expect(screen.queryByRole('textbox')).toBeNull()
})

test('outside a row it can carry its own reason', () => {
  render(<LockedValue reason="Set by the environment.">8443</LockedValue>)
  expect(screen.getByText('Set by the environment.')).toBeInTheDocument()
})
