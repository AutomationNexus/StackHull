import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, test } from 'vitest'
import { SETTINGS_GROUPS } from '../../nav'
import { renderAt } from '../../test/render'
import { Hub } from './Hub'

const type = (text: string) => userEvent.type(screen.getByRole('searchbox', { name: 'Search settings' }), text)

test('shows every settings page as a tile, under its group', () => {
  renderAt(<Hub />, '/settings')
  expect(screen.getByRole('heading', { level: 1, name: 'Settings' })).toBeInTheDocument()
  expect(screen.getAllByRole('heading', { level: 2 }).map((h) => h.textContent)).toEqual(SETTINGS_GROUPS.map((g) => g.label))
  const hrefs = screen.getAllByRole('link').map((l) => l.getAttribute('href'))
  for (const g of SETTINGS_GROUPS) for (const p of [...g.pages, ...(g.also ?? [])]) expect(hrefs, p.path).toContain(p.path)
})

test('the search finds a single setting by name and says how many there are', async () => {
  renderAt(<Hub />, '/settings')
  await type('time zone')
  const results = await screen.findByRole('region', { name: 'Search results' })
  const hit = await within(results).findByRole('link', { name: /^Time zone General/ })
  expect(hit.getAttribute('href')).toMatch(/^\/settings\/general/)
  expect(screen.getByText(/^\d+ results?$/)).toBeInTheDocument()
  expect(screen.queryByRole('heading', { level: 2 })).toBeNull()
})

test('the search says when nothing matches, and an empty field brings the tiles back', async () => {
  renderAt(<Hub />, '/settings')
  await type('zzzz')
  expect(await screen.findByText('No setting found.')).toBeInTheDocument()
  await userEvent.clear(screen.getByRole('searchbox'))
  expect(screen.getAllByRole('heading', { level: 2 })).toHaveLength(SETTINGS_GROUPS.length)
})
