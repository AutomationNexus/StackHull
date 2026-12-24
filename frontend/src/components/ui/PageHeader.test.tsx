import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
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

test('a detail page can add the way back, an icon, a state and facts; the h1 stays the plain title', () => {
  render(
    <MemoryRouter>
      <PageHeader title="Plex" back={{ to: '/apps', label: 'Installed apps' }} icon={<svg data-testid="icon" />} status={<span>Running</span>} meta="1.40" />
    </MemoryRouter>,
  )
  expect(screen.getByRole('heading', { level: 1, name: 'Plex' })).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'Installed apps' })).toHaveAttribute('href', '/apps')
  for (const text of ['Running', '1.40']) expect(screen.getByText(text)).toBeInTheDocument()
  expect(screen.getByTestId('icon')).toBeInTheDocument()
})
