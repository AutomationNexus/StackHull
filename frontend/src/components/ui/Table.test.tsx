import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, test, vi } from 'vitest'
import { Table, type Column } from './Table'

type Row = { app: string; cpu: number }
const ROWS: Row[] = [{ app: 'sonarr', cpu: 2.1 }, { app: 'radarr', cpu: 1.4 }]
const COLUMNS: Column<Row>[] = [
  { key: 'app', label: 'App', sort: true },
  { key: 'cpu', label: 'CPU %', num: true, sort: true, render: (row) => row.cpu.toFixed(1) },
]

test('is a named table with a header row and one row per item', () => {
  render(<Table caption="Apps" columns={COLUMNS} rows={ROWS} />)
  expect(screen.getByRole('table', { name: 'Apps' })).toBeInTheDocument()
  expect(screen.getByRole('columnheader', { name: 'App' })).toBeInTheDocument()
  expect(screen.getAllByRole('row')).toHaveLength(3)
  expect(screen.getByRole('cell', { name: '2.1' })).toBeInTheDocument()
})

test('the header reports the current sort and asks for the other direction on Enter', async () => {
  const onSort = vi.fn()
  render(<Table columns={COLUMNS} rows={ROWS} sort={{ key: 'app', dir: 'asc' }} onSort={onSort} />)
  expect(screen.getByRole('columnheader', { name: 'App' })).toHaveAttribute('aria-sort', 'ascending')
  expect(screen.getByRole('columnheader', { name: 'CPU %' })).toHaveAttribute('aria-sort', 'none')
  screen.getByRole('button', { name: 'App' }).focus()
  await userEvent.keyboard('{Enter}')
  expect(onSort).toHaveBeenCalledWith('app', 'desc')
})

test('Space on a header sorts too', async () => {
  const onSort = vi.fn()
  render(<Table columns={COLUMNS} rows={ROWS} onSort={onSort} />)
  screen.getByRole('button', { name: 'CPU %' }).focus()
  await userEvent.keyboard(' ')
  expect(onSort).toHaveBeenCalledWith('cpu', 'asc')
})

test('the scroll wrapper is a Tab stop, and unnamed when the table has no name', () => {
  const { container } = render(<Table columns={COLUMNS} rows={ROWS} />)
  const wrap = container.querySelector('.table-wrap') as HTMLElement
  expect(wrap).toBeInTheDocument()
  expect(wrap).toHaveAttribute('tabindex', '0')
  expect(wrap).not.toHaveAttribute('role')
  expect(wrap).not.toHaveAttribute('aria-label')
})

test('a caption names the scrollable region as well as the table', () => {
  render(<Table caption="Apps" columns={COLUMNS} rows={ROWS} />)
  const region = screen.getByRole('region', { name: 'Apps' })
  expect(region).toHaveClass('table-wrap')
  expect(region).toHaveAttribute('tabindex', '0')
  expect(screen.getByRole('table', { name: 'Apps' })).toBeInTheDocument()
})

test('a label names the scrollable region in place of a caption', () => {
  render(<Table label="Running apps" columns={COLUMNS} rows={ROWS} />)
  expect(screen.getByRole('region', { name: 'Running apps' })).toHaveClass('table-wrap')
})

test('a label takes precedence over a caption for the region name', () => {
  render(<Table label="Running apps" caption="Apps" columns={COLUMNS} rows={ROWS} />)
  expect(screen.getByRole('region', { name: 'Running apps' })).toHaveClass('table-wrap')
  expect(screen.queryByRole('region', { name: 'Apps' })).toBeNull()
  expect(screen.getByRole('table', { name: 'Apps' })).toBeInTheDocument() // the caption still names the table
})

test('an empty table shows the empty state row', () => {
  render(<Table columns={COLUMNS} rows={[]} empty="No apps" />)
  expect(screen.getByRole('heading', { name: 'No apps' })).toBeInTheDocument()
  expect(screen.getAllByRole('row')).toHaveLength(2)
})
