import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, test, vi } from 'vitest'
import { Input } from './Field'
import { Segmented, Toolbar } from './Toolbar'

const OPTIONS = [['all', 'All'], ['running', 'Running']] as const

test('is a labelled toolbar with a segmented group', () => {
  render(
    <Toolbar label="Filters">
      <Input aria-label="Search apps" />
      <Segmented label="Show" value="all" options={OPTIONS} onChange={() => {}} />
    </Toolbar>,
  )
  expect(screen.getByRole('toolbar', { name: 'Filters' })).toBeInTheDocument()
  expect(screen.getByRole('group', { name: 'Show' })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'All' })).toHaveAttribute('aria-pressed', 'true')
  expect(screen.getByRole('button', { name: 'Running' })).toHaveAttribute('aria-pressed', 'false')
})

test('pressing a segment reports its value', async () => {
  const onChange = vi.fn()
  render(<Segmented label="Show" value="all" options={OPTIONS} onChange={onChange} />)
  await userEvent.click(screen.getByRole('button', { name: 'Running' }))
  expect(onChange).toHaveBeenCalledWith('running')
})
