import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, test, vi } from 'vitest'
import { ActionMenu } from './ActionMenu'

function setup() {
  const stop = vi.fn()
  render(<>
    <ActionMenu label="Actions for Plex" items={[
      { label: 'Stop', name: 'Stop Plex', onSelect: stop }, { label: 'Remove…', onSelect: vi.fn(), danger: true, disabled: true },
    ]}>Menu</ActionMenu>
    <button type="button">elsewhere</button>
  </>)
  return { stop, trigger: screen.getByRole('button', { name: 'Actions for Plex' }) }
}

test('the entries exist only while the menu is open, and choosing one closes it', async () => {
  const { stop, trigger } = setup()
  expect(trigger).toHaveAttribute('aria-expanded', 'false')
  expect(screen.queryByRole('button', { name: 'Stop Plex' })).toBeNull()
  await userEvent.click(trigger)
  expect(trigger).toHaveAttribute('aria-expanded', 'true')
  expect(screen.getByRole('button', { name: 'Remove…' })).toBeDisabled()
  await userEvent.click(screen.getByRole('button', { name: 'Stop Plex' }))
  expect(stop).toHaveBeenCalledOnce()
  expect(screen.queryByRole('button', { name: 'Stop Plex' })).toBeNull()
  expect(trigger).toHaveFocus()
})

test('Escape closes it and gives the focus back', async () => {
  const { trigger } = setup()
  await userEvent.click(trigger)
  await userEvent.tab()
  expect(screen.getByRole('button', { name: 'Stop Plex' })).toHaveFocus()
  await userEvent.keyboard('{Escape}')
  expect(screen.queryByRole('button', { name: 'Stop Plex' })).toBeNull()
  expect(trigger).toHaveFocus()
})

test('a click elsewhere closes it', async () => {
  const { trigger } = setup()
  await userEvent.click(trigger)
  await userEvent.click(screen.getByRole('button', { name: 'elsewhere' }))
  expect(trigger).toHaveAttribute('aria-expanded', 'false')
})
