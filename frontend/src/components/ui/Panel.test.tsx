import { render, screen } from '@testing-library/react'
import { expect, test } from 'vitest'
import { Panel } from './Panel'

test('is a region labelled by its heading', () => {
  render(<Panel title="Jobs"><p>No jobs running.</p></Panel>)
  expect(screen.getByRole('region', { name: 'Jobs' })).toHaveTextContent('No jobs running.')
  expect(screen.getByRole('heading', { level: 2, name: 'Jobs' })).toBeInTheDocument()
})

test('shows a trailing control in the head', () => {
  render(<Panel title="Apps" actions={<button type="button">Refresh</button>}><p>body</p></Panel>)
  expect(screen.getByRole('button', { name: 'Refresh' })).toBeInTheDocument()
})

test('loading replaces the content with a busy skeleton', () => {
  const { container } = render(<Panel title="Jobs" loading><p>hidden content</p></Panel>)
  expect(screen.getByRole('region', { name: 'Jobs' })).toHaveAttribute('aria-busy', 'true')
  expect(screen.queryByText('hidden content')).toBeNull()
  expect(container.querySelectorAll('.skeleton')).toHaveLength(3)
})
