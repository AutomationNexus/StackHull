/* where the keyboard focus goes when a dialog closes: its opener, or the part of the page the opener stood in */
import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useEffect, useState } from 'react'
import { expect, test } from 'vitest'
import { useModal } from './useModal'

function Dialog({ name, onClose, children }: { name: string; onClose: () => void; children?: React.ReactNode }) {
  return <dialog ref={useModal()} aria-label={name}><button autoFocus onClick={onClose}>{`Close ${name}`}</button>{children}</dialog>
}

let set: (s: { busy?: boolean; gone?: boolean; noPanel?: boolean }) => void

function Page({ onClosed = {} }: { onClosed?: { busy?: boolean; gone?: boolean; noPanel?: boolean } }) {
  const [open, setOpen] = useState(false)
  const [state, setState] = useState<{ busy?: boolean; gone?: boolean; noPanel?: boolean }>({})
  useEffect(() => { set = setState }, [])
  return (
    <main id="content" tabIndex={-1}>
      {!state.noPanel && (
        <section aria-label="Panel">
          {!state.gone && <button disabled={state.busy} onClick={() => setOpen(true)}>Start</button>}
          <button>Other</button>
        </section>
      )}
      {open && <Dialog name="ask" onClose={() => { setOpen(false); setState(onClosed) }} />}
    </main>
  )
}

const throughDialog = async () => {
  await userEvent.click(screen.getByRole('button', { name: 'Start' }))
  screen.getByRole('button', { name: 'Close ask' }).focus()
  await userEvent.keyboard('{Enter}')
}

test('the opener has the focus again', async () => {
  render(<Page />)
  await throughDialog()
  expect(screen.getByRole('button', { name: 'Start' })).toHaveFocus()
})

test.each([['disabled', { busy: true }], ['gone', { gone: true }]])('an opener that is %s as the dialog closes hands over to its panel', async (_, onClosed) => {
  render(<Page onClosed={onClosed} />)
  await throughDialog()
  expect(screen.getByRole('region', { name: 'Panel' })).toHaveFocus()
})

test.each([['disabled', { busy: true }], ['gone', { gone: true }]])('an opener that is %s a moment later hands over to its panel', async (_, later) => {
  render(<Page />)
  await throughDialog()
  expect(screen.getByRole('button', { name: 'Start' })).toHaveFocus()
  act(() => set(later))
  await waitFor(() => expect(screen.getByRole('region', { name: 'Panel' })).toHaveFocus())
})

test('the page takes over when the panel is gone as well', async () => {
  render(<Page onClosed={{ noPanel: true }} />)
  await throughDialog()
  expect(screen.getByRole('main')).toHaveFocus()
})

test('a focus the user moved is left alone', async () => {
  render(<Page />)
  await throughDialog()
  await userEvent.tab()
  act(() => set({ busy: true }))
  await act(async () => {})
  expect(screen.getByRole('button', { name: 'Other' })).toHaveFocus()
})

test('when a dialog on top of a dialog closes and takes it along, the first opener gets the focus', async () => {
  function Nested() {
    const [open, setOpen] = useState(0)
    return (
      <main id="content" tabIndex={-1}>
        <button onClick={() => setOpen(1)}>Start</button>
        {open > 0 && (
          <Dialog name="outer" onClose={() => {}}>
            <button disabled={open === 3} onClick={() => setOpen(2)}>Go on</button>
            <button onClick={() => setOpen(0)}>Finish</button>
          </Dialog>
        )}
        {open === 2 && <Dialog name="inner" onClose={() => setOpen(3)} />}
      </main>
    )
  }
  render(<Nested />)
  await userEvent.click(screen.getByRole('button', { name: 'Start' }))
  await userEvent.click(screen.getByRole('button', { name: 'Go on' }))
  screen.getByRole('button', { name: 'Close inner' }).focus()
  await userEvent.keyboard('{Enter}')
  expect(screen.getByRole('dialog', { name: 'outer' })).toHaveFocus()
  await userEvent.click(screen.getByRole('button', { name: 'Finish' }))
  await waitFor(() => expect(screen.getByRole('button', { name: 'Start' })).toHaveFocus())
})
