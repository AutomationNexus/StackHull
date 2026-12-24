/* The ship is decoration: hidden from assistive technology, no focusable part, icons only as images. */
import { fireEvent, render } from '@testing-library/react'
import { expect, test } from 'vitest'
import type { Tile } from './appLink'
import { Sea, Ship } from './Ship'
import { DECK_MAX } from './shipLayout'

const app = (id: string, over: Partial<Tile> = {}) => ({ id, name: id, state: 'running', unhealthy: false, has_icon: false, ...over }) as Tile

test('the drawing is hidden and holds one container per app', () => {
  const { container } = render(<Ship name="hullbox" apps={[app('alpha'), app('beta', { state: 'stopped' }), app('gamma', { unhealthy: true })]} />)
  const svg = container.querySelector('svg')!
  expect(svg).toHaveAttribute('aria-hidden', 'true')
  expect(svg.querySelector('a, button, [tabindex], script')).toBeNull()
  expect([...svg.querySelectorAll('.dash-box')].map((b) => b.getAttribute('data-state'))).toEqual(['ok', 'warn', 'stopped'])
  expect(svg.querySelectorAll('.dash-hang')).toHaveLength(1)
  expect(svg.querySelector('.dash-hull-name')).toHaveTextContent('HULLBOX')
})

test('an icon is an image from the server, and a letter when there is none or it does not load', () => {
  const { container } = render(<Ship name={null} apps={[app('alpha', { has_icon: true }), app('beta')]} />)
  const image = container.querySelector('image')!
  expect(image).toHaveAttribute('href', '/api/apps/alpha/icon')
  expect([...container.querySelectorAll('.dash-box-letter')].map((t) => t.textContent)).toEqual(['B'])
  fireEvent.error(image)
  expect([...container.querySelectorAll('.dash-box-letter')].map((t) => t.textContent)).toEqual(['A', 'B'])
  expect(container.querySelector('.dash-hull-name')).toHaveTextContent('STACKHULL')
})

test('a long host name is cut and a fleet larger than the deck is counted', () => {
  const { container } = render(<Ship name="a-very-long-host-name" apps={Array.from({ length: DECK_MAX + 4 }, (_, i) => app(`x${i}`))} />)
  expect(container.querySelector('.dash-hull-name')).toHaveTextContent('A-VERY-LONG-HOS…')
  expect(container.querySelector('.dash-box-more')).toHaveTextContent('+5')
})

test('the water is hidden too', () => {
  const { container } = render(<Sea />)
  expect(container.firstChild).toHaveAttribute('aria-hidden', 'true')
})
