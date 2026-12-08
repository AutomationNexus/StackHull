/* WP-337(d): the product mark: inline SVG (the CSP allows no external image), decorative, with the wordmark. */
import { render, screen } from '@testing-library/react'
import { expect, test } from 'vitest'
import { Brand } from './Brand'

test('the wordmark is real text and the mark is hidden from assistive tech', () => {
  const { container } = render(<Brand />)
  expect(screen.getByText('Stackhull')).toBeInTheDocument()
  const svg = container.querySelector('svg')
  expect(svg).toHaveAttribute('aria-hidden', 'true')
  expect(container.querySelector('.brand')).not.toHaveClass('brand-large')
})

test('the large variant is only a class, not a second name', () => {
  const { container } = render(<Brand large />)
  expect(container.querySelector('.brand')).toHaveClass('brand-large')
  expect(screen.getAllByText('Stackhull')).toHaveLength(1)
})
