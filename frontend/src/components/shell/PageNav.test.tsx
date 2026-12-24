import { screen, within } from '@testing-library/react'
import { expect, test } from 'vitest'
import { renderAt } from '../../test/render'
import { PageNav } from './PageNav'

test('the pages of an area are tabs on each of them, with the current one marked', () => {
  renderAt(<PageNav />, '/logs')
  const tabs = within(screen.getByRole('navigation', { name: 'Activity pages' })).getAllByRole('link')
  expect(tabs.map((t) => [t.textContent, t.getAttribute('href')])).toEqual([['Jobs', '/jobs'], ['Logs', '/logs'], ['Audit log', '/audit']])
  expect(tabs.map((t) => t.getAttribute('aria-current'))).toEqual([null, 'page', null])
})

test('a deeper page shows the way back instead, and its last part is not a link', () => {
  renderAt(<PageNav />, '/settings/dns')
  const crumbs = within(screen.getByRole('navigation', { name: 'Breadcrumb' })).getAllByRole('listitem')
  expect(crumbs.map((c) => c.textContent)).toEqual(['Settings', 'DNS'])
  expect(within(crumbs[0]).getByRole('link')).toHaveAttribute('href', '/settings')
  expect(within(crumbs[1]).queryByRole('link')).toBeNull()
  expect(crumbs[1]).toHaveAttribute('aria-current', 'page')
})

test('a page that is alone in its area needs neither', () => {
  renderAt(<PageNav />, '/store')
  expect(screen.queryByRole('navigation')).toBeNull()
})
