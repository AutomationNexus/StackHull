import { screen, within } from '@testing-library/react'
import { expect, test } from 'vitest'
import { SETTINGS_GROUPS } from '../../nav'
import { renderAt } from '../../test/render'
import { SettingsMenu } from './SettingsMenu'

test('lists every settings page under its group and marks the current one', () => {
  renderAt(<SettingsMenu />, '/settings/vpn')
  const menu = screen.getByRole('navigation', { name: 'Settings' })
  expect(within(menu).getAllByRole('list')).toHaveLength(SETTINGS_GROUPS.length)
  const network = within(menu).getByRole('list', { name: 'Network' })
  expect(within(network).getByRole('link', { name: 'Shared VPN' })).toHaveAttribute('aria-current', 'page')
  expect(within(menu).getAllByRole('link').filter((l) => l.hasAttribute('aria-current'))).toHaveLength(1)
  expect(within(menu).getByRole('link', { name: 'Update policy' })).toHaveAttribute('href', '/settings/updates')
})
