import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useEffect, useState } from 'react'
import { Link, MemoryRouter } from 'react-router'
import { expect, test } from 'vitest'
import { renderInDataRouter } from '../../test/dataRouter'
import { LeaveGuard } from './LeaveGuard'

const page = (when: boolean) => (
  <><LeaveGuard when={when} message="You have 2 unsaved changes." /><Link to="/other">Other</Link><Link to="/page?tab=2">Tab</Link><Link to="/login">Sign in</Link></>
)
const dialog = () => screen.queryByRole('dialog', { name: 'Leave without saving?' })
/** Would closing the tab ask? */
const closing = () => { const e = new Event('beforeunload', { cancelable: true }); window.dispatchEvent(e); return e.defaultPrevented }

test('a link asks first: staying keeps the page, leaving goes on', async () => {
  const { router } = renderInDataRouter(page(true))
  await userEvent.click(screen.getByRole('link', { name: 'Other' }))
  expect(dialog()).toHaveTextContent('You have 2 unsaved changes.')
  await userEvent.click(screen.getByRole('button', { name: 'Stay here' }))
  expect(dialog()).toBeNull()
  expect(router.state.location.pathname).toBe('/page')
  await userEvent.click(screen.getByRole('link', { name: 'Other' }))
  await userEvent.click(screen.getByRole('button', { name: 'Discard and leave' }))
  expect(await screen.findByTestId('where')).toHaveTextContent('/other')
})

test('a move that no link started asks too, a change of the query does not', async () => {
  const { router } = renderInDataRouter(<><LeaveGuard when message="Unsaved." /><p>page</p></>)
  await act(() => router.navigate('/page?step=2'))
  expect(dialog()).toBeNull() // the same page with another query: nothing is lost
  await act(() => router.navigate('/other'))
  expect(dialog()).not.toBeNull()
})

test('the sign-in page is never held back, and without edits nothing asks', async () => {
  const first = renderInDataRouter(page(true))
  await userEvent.click(screen.getByRole('link', { name: 'Sign in' }))
  expect(await screen.findByTestId('where')).toHaveTextContent('/login')
  first.unmount()
  renderInDataRouter(page(false))
  expect(closing()).toBe(false)
  await userEvent.click(screen.getByRole('link', { name: 'Other' }))
  expect(await screen.findByTestId('where')).toHaveTextContent('/other')
})

test('closing the tab asks while there are edits, in a plain router as well', () => {
  const { unmount } = render(<MemoryRouter>{page(true)}</MemoryRouter>)
  expect(closing()).toBe(true)
  unmount()
  expect(closing()).toBe(false)
})

test('staying gives the focus back to the link that was followed', async () => {
  renderInDataRouter(page(true))
  await userEvent.click(screen.getByRole('link', { name: 'Other' }))
  await userEvent.click(screen.getByRole('button', { name: 'Stay here' }))
  expect(screen.getByRole('link', { name: 'Other' })).toHaveFocus()
})

test('when the edits are saved while it asks, the move goes on', async () => {
  function Saving() {
    const [when, setWhen] = useState(true)
    useEffect(() => {
      const done = () => setWhen(false)
      window.addEventListener('test-saved', done)
      return () => window.removeEventListener('test-saved', done)
    }, [])
    return page(when)
  }
  renderInDataRouter(<Saving />)
  await userEvent.click(screen.getByRole('link', { name: 'Other' }))
  expect(dialog()).not.toBeNull()
  act(() => { window.dispatchEvent(new Event('test-saved')) })
  expect(await screen.findByTestId('where')).toHaveTextContent('/other')
  expect(dialog()).toBeNull()
})
