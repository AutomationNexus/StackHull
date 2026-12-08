import { render, screen } from '@testing-library/react'
import { expect, test } from 'vitest'
import { Meter } from './Meter'
import { StatTile } from './StatTile'

test('shows the label, the figure as text and the meta line', () => {
  render(<StatTile label="Apps running" value="11 / 12" meta="checked 4 min ago" />)
  expect(screen.getByText('Apps running')).toBeInTheDocument()
  expect(screen.getByText('11 / 12')).toBeInTheDocument()
  expect(screen.getByText('checked 4 min ago')).toBeInTheDocument()
})

test('can be a list item carrying a meter', () => {
  render(<ul><StatTile as="li" label="Disk /srv" value="81 %"><Meter label="Disk /srv" value={81} tone="warn" /></StatTile></ul>)
  expect(screen.getByRole('listitem')).toHaveTextContent('81 %')
  expect(screen.getByRole('meter', { name: 'Disk /srv' })).toBeInTheDocument()
})
