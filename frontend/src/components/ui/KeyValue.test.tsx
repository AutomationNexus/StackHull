import { render, screen } from '@testing-library/react'
import { expect, test } from 'vitest'
import { KeyValue } from './KeyValue'

test('is a description list of terms and values', () => {
  const { container } = render(
    <KeyValue items={[
      { term: 'Image', value: 'registry.example.com/sonarr:4.0.10' },
      { term: 'Address', value: '10.89.0.12' },
    ]} />,
  )
  expect(container.querySelectorAll('dt')).toHaveLength(2)
  expect(container.querySelectorAll('dd')).toHaveLength(2)
  expect(screen.getByText('Image')).toBeInTheDocument()
  expect(screen.getByText('10.89.0.12')).toBeInTheDocument()
})

test('is labelled when given a label', () => {
  const { container } = render(<KeyValue label="Details" items={[{ term: 'Port', value: '8989' }]} />)
  expect(container.querySelector('dl')).toHaveAttribute('aria-label', 'Details')
})
