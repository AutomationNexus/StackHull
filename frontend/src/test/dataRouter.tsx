import { render } from '@testing-library/react'
import type { ReactElement } from 'react'
import { createMemoryRouter } from 'react-router'
import { RouterProvider } from 'react-router/dom'
import { Where } from './render'

/**
 * Render `ui` at `route` inside a data router, as main.tsx has it: needed to test that leaving with unsaved edits
 * asks first (`renderAt` has a plain router, where the guard stays quiet). Other paths show their address.
 */
export function renderInDataRouter(ui: ReactElement, route = '/page') {
  const router = createMemoryRouter([{ path: route.split(/[?#]/)[0], element: ui }, { path: '*', element: <Where /> }], { initialEntries: [route] })
  return { router, ...render(<RouterProvider router={router} />) }
}
