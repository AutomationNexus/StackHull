import { render, screen } from '@testing-library/react'
import { createMemoryRouter } from 'react-router'
import { RouterProvider } from 'react-router/dom'
import { expect, test, vi } from 'vitest'
import { CrashPage } from './CrashPage'

function crash(thrown: unknown) {
  vi.spyOn(console, 'error').mockImplementation(() => {})
  const Broken = () => { throw thrown }
  render(<RouterProvider router={createMemoryRouter([{ path: '*', errorElement: <CrashPage />, element: <Broken /> }])} />)
}

test('says what stopped, that the apps keep running, and offers a reload', () => {
  crash(new Error('no such chunk'))
  expect(screen.getByRole('heading', { level: 1, name: 'Something went wrong' })).toBeVisible()
  expect(screen.getByRole('alert')).toHaveTextContent('Your apps keep running')
  expect(screen.getByText('no such chunk')).toBeVisible()
  expect(screen.getByRole('button', { name: 'Reload' })).toBeEnabled()
})

test('something thrown that is no Error is shown as text', () => {
  crash('plain text')
  expect(screen.getByText('plain text')).toBeVisible()
})
