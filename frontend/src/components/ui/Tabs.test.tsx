import { useState } from 'react'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, test } from 'vitest'
import { Tabs } from './Tabs'

const TABS = [
  { id: 'overview', label: 'Overview' },
  { id: 'settings', label: 'Settings' },
  { id: 'logs', label: 'Logs' },
]

function Demo() {
  const [value, setValue] = useState('overview')
  return <Tabs label="App sections" tabs={TABS} value={value} onChange={setValue} />
}

test('is a labelled tablist with only the selected tab in the Tab order', () => {
  render(<Demo />)
  expect(screen.getByRole('tablist', { name: 'App sections' })).toBeInTheDocument()
  expect(screen.getByRole('tab', { name: 'Overview' })).toHaveAttribute('aria-selected', 'true')
  expect(screen.getByRole('tab', { name: 'Overview' })).toHaveAttribute('tabindex', '0')
  expect(screen.getByRole('tab', { name: 'Logs' })).toHaveAttribute('aria-selected', 'false')
  expect(screen.getByRole('tab', { name: 'Logs' })).toHaveAttribute('tabindex', '-1')
})

test('arrows move focus without selecting, Enter and Space select', async () => {
  render(<Demo />)
  const overview = screen.getByRole('tab', { name: 'Overview' })
  overview.focus()
  await userEvent.keyboard('{ArrowRight}')
  const settings = screen.getByRole('tab', { name: 'Settings' })
  expect(settings).toHaveFocus()
  expect(settings).toHaveAttribute('aria-selected', 'false')
  await userEvent.keyboard('{Enter}')
  expect(settings).toHaveAttribute('aria-selected', 'true')
  await userEvent.keyboard('{ArrowLeft}')
  expect(overview).toHaveFocus()
  await userEvent.keyboard(' ')
  expect(overview).toHaveAttribute('aria-selected', 'true')
})

test('Home and End jump to the ends and the arrows wrap', async () => {
  render(<Demo />)
  screen.getByRole('tab', { name: 'Overview' }).focus()
  await userEvent.keyboard('{End}')
  expect(screen.getByRole('tab', { name: 'Logs' })).toHaveFocus()
  await userEvent.keyboard('{ArrowRight}')
  expect(screen.getByRole('tab', { name: 'Overview' })).toHaveFocus()
  await userEvent.keyboard('{Home}')
  expect(screen.getByRole('tab', { name: 'Overview' })).toHaveFocus()
})

test('idPrefix gives each tab an id a panel can point at; omitting it leaves tabs without an id', () => {
  const { rerender } = render(<Tabs label="App sections" tabs={TABS} value="overview" onChange={() => {}} />)
  expect(screen.getByRole('tab', { name: 'Overview' })).not.toHaveAttribute('id')
  rerender(<Tabs label="App sections" tabs={TABS} value="overview" onChange={() => {}} idPrefix="demo" />)
  expect(screen.getByRole('tab', { name: 'Overview' })).toHaveAttribute('id', 'demo-tab-overview')
  expect(screen.getByRole('tab', { name: 'Settings' })).toHaveAttribute('id', 'demo-tab-settings')
  expect(screen.getByRole('tab', { name: 'Logs' })).toHaveAttribute('id', 'demo-tab-logs')
})
