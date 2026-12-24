import { render, screen } from '@testing-library/react'
import { expect, test } from 'vitest'
import { StatusHero } from './StatusHero'

test('holds the one h1, the state in words, the facts and the actions', () => {
  render(
    <StatusHero tone="ok" label="Healthy" title="All good" lead="Nothing needs you." facts={[{ term: 'Checks', value: '12' }]}
      actions={<button>Run checks</button>} art={<svg data-testid="art" />} />,
  )
  expect(screen.getByRole('heading', { level: 1, name: 'All good' })).toBeInTheDocument()
  expect(screen.getByText('Healthy')).toBeInTheDocument()
  expect(screen.getByText('Nothing needs you.')).toBeInTheDocument()
  expect(screen.getByText('Checks').nextElementSibling).toHaveTextContent('12')
  expect(screen.getByRole('button', { name: 'Run checks' })).toBeInTheDocument()
  expect(screen.getByTestId('art').closest('[aria-hidden="true"]')).not.toBeNull()
})

test('what is not given leaves no empty element', () => {
  const { container } = render(<StatusHero tone="fail" label="Failing" title="Something is wrong" />)
  expect(container.querySelector('dl, .actions, p, [aria-hidden="true"] svg')).toBeNull()
})
