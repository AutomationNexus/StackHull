// LeaveGuard: asks before unsaved edits are lost, on a link inside the panel and on closing or reloading the tab.
// SaveBar contains one; use it alone only on a page without a save bar. The router supports one guard at a time.
import { useContext, useEffect } from 'react'
import { UNSAFE_DataRouterContext as DataRouterContext, useBlocker } from 'react-router'
import { markUnsaved } from '../../lib/unsaved'
import { ConfirmDialog } from './ConfirmDialog'

type Props = {
  when: boolean
  /** "You have 3 unsaved changes on this page." */
  message: string
}

export function LeaveGuard({ when, message }: Props) {
  useEffect(() => {
    if (!when) return
    const ask = (e: BeforeUnloadEvent) => e.preventDefault()
    window.addEventListener('beforeunload', ask)
    return () => window.removeEventListener('beforeunload', ask)
  }, [when])
  // Log out is not a move the router can hold back: the account menu asks for itself, with this message.
  useEffect(() => when ? markUnsaved(message) : undefined, [when, message])
  // A blocker needs a data router: the panel has one (main.tsx), a unit test in a plain MemoryRouter does not.
  return useContext(DataRouterContext) ? <RouteGuard when={when} message={message} /> : null
}

function RouteGuard({ when, message }: Props) {
  const blocker = useBlocker(({ currentLocation, nextLocation }) =>
    // The sign-in page is where an expired session goes: holding that back would leave a page that can't save.
    when && nextLocation.pathname !== currentLocation.pathname && nextLocation.pathname !== '/login')
  // Saved while the question was open: nothing is lost any more, so the move that was asked for goes on.
  useEffect(() => { if (!when && blocker.state === 'blocked') blocker.proceed() }, [when, blocker])
  if (!when || blocker.state !== 'blocked') return null
  return (
    <ConfirmDialog title="Leave without saving?" confirmLabel="Discard and leave" cancelLabel="Stay here"
      onConfirm={() => blocker.proceed()} onCancel={() => blocker.reset()}>
      {message}
    </ConfirmDialog>
  )
}
