/* The page for an address that is no page: one heading, and a way back that does not depend on the nav.
   That it sits inside the shell and behind the sign-in gate is covered in App.test.tsx. */
import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { expect, test } from 'vitest'
import { NotFound } from './NotFound'

test('says the page is not found and links back to the dashboard', () => {
  render(<MemoryRouter initialEntries={['/no-such-page']}><NotFound /></MemoryRouter>)
  expect(screen.getByRole('heading', { level: 1, name: 'Page not found' })).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'Go to the dashboard' })).toHaveAttribute('href', '/')
  // the shell supplies the main landmark; a second one here would be a duplicate
  expect(screen.queryByRole('main')).not.toBeInTheDocument()
})
