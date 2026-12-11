/* The product mark: inline SVG (the CSP allows no external image), decorative, with the wordmark. */
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { render, screen } from '@testing-library/react'
import { expect, test } from 'vitest'
import { Brand } from './Brand'

test('the wordmark is real text and the mark is hidden from assistive tech', () => {
  const { container } = render(<Brand />)
  expect(screen.getByText('StackHull')).toBeInTheDocument()
  const svg = container.querySelector('svg')
  expect(svg).toHaveAttribute('aria-hidden', 'true')
  expect(container.querySelector('.brand')).not.toHaveClass('brand-large')
})

test('the large variant is only a class, not a second name', () => {
  const { container } = render(<Brand large />)
  expect(container.querySelector('.brand')).toHaveClass('brand-large')
  expect(screen.getAllByText('StackHull')).toHaveLength(1)
})

test('the mark takes its colour from the accent token, so it follows the theme', () => {
  const { container } = render(<Brand />)
  expect(container.querySelector('svg')).toHaveAttribute('fill', 'var(--accent-text)')
})

test('the slot is drawn only in the large mark; the small mark stays three plain shapes', () => {
  const small = render(<Brand />).container.querySelectorAll('svg path')
  const large = render(<Brand large />).container.querySelectorAll('svg path')
  expect(small).toHaveLength(3)
  expect(large).toHaveLength(3)
  const subpaths = (nodes: NodeListOf<Element>) => (nodes[0].getAttribute('d') ?? '').split('Z').filter(Boolean).length
  expect(subpaths(small)).toBe(1)
  expect(subpaths(large)).toBe(2)
})

test('the component holds no colour literal: every value comes from a token', () => {
  const source = readFileSync(join(import.meta.dirname, 'Brand.tsx'), 'utf8')
  expect(source).not.toMatch(/#[0-9a-fA-F]{3,8}\b/)
  expect(source).not.toMatch(/\b(?:rgb|rgba|hsl|hsla)\(/)
})
