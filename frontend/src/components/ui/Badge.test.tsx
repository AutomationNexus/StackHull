import { render, screen } from '@testing-library/react'
import { expect, test } from 'vitest'
import { Badge } from './Badge'

test('puts a decorative dot next to the word and the tone', () => {
  const { container } = render(<Badge tone="ok" dot>running</Badge>)
  expect(screen.getByText('running')).toBeInTheDocument()
  expect(container.querySelector('.badge')).toHaveAttribute('data-tone', 'ok')
  expect(container.querySelector('.dot')).toHaveAttribute('aria-hidden', 'true')
})

test('a neutral badge has no tone and no dot', () => {
  const { container } = render(<Badge>custom</Badge>)
  expect(container.querySelector('.badge')).not.toHaveAttribute('data-tone')
  expect(container.querySelector('.dot')).toBeNull()
})
