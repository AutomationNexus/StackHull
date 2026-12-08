import { render, screen } from '@testing-library/react'
import { expect, test } from 'vitest'
import { Button } from './Button'
import { PageHeader } from './PageHeader'

test('is the one h1 with a summary and the actions', () => {
  render(<PageHeader title="Connections" summary="Who talks to whom." actions={<Button>Sync all</Button>} />)
  expect(screen.getByRole('heading', { level: 1, name: 'Connections' })).toBeInTheDocument()
  expect(screen.getByText('Who talks to whom.')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Sync all' })).toBeInTheDocument()
})

test('omits the summary and actions when not given', () => {
  const { container } = render(<PageHeader title="Activity" />)
  expect(container.querySelector('p')).toBeNull()
  expect(container.querySelector('.actions')).toBeNull()
})
