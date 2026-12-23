import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, test, vi } from 'vitest'
import { FilterBar } from './FilterBar'

test('names the group, reports typing and says how many are left', async () => {
  const onChange = vi.fn()
  render(<FilterBar label="Filter apps" search={{ label: 'Search apps', value: '', onChange }} count="12 apps"><button>Running</button></FilterBar>)
  expect(screen.getByRole('group', { name: 'Filter apps' })).toBeInTheDocument()
  await userEvent.type(screen.getByRole('searchbox', { name: 'Search apps' }), 'p')
  expect(onChange).toHaveBeenCalledWith('p')
  expect(screen.getByText('12 apps')).toHaveAttribute('aria-live', 'polite')
  expect(screen.getByRole('button', { name: 'Running' })).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Clear filters' })).toBeNull()
})

test('Clear filters is there while something is set', async () => {
  const onClear = vi.fn()
  render(<FilterBar label="Filter apps" onClear={onClear} />)
  expect(screen.queryByRole('searchbox')).toBeNull()
  await userEvent.click(screen.getByRole('button', { name: 'Clear filters' }))
  expect(onClear).toHaveBeenCalledTimes(1)
})
