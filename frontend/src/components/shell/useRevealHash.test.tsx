import { act, screen, waitFor } from '@testing-library/react'
import { useState } from 'react'
import { expect, test } from 'vitest'
import { renderAt } from '../../test/render'
import { useRevealHash } from './useRevealHash'

function Page() {
  const [on, setOn] = useState(false)
  useRevealHash()
  return <><button onClick={() => setOn(true)}>load</button><input aria-label="other" />{on && <input id="my row" aria-label="row" />}</>
}

test('waits for the setting to appear, then puts the focus on it', async () => {
  renderAt(<Page />, '/settings/general#my%20row')
  expect(document.body).toHaveFocus()
  act(() => screen.getByRole('button', { name: 'load' }).click())
  await waitFor(() => expect(screen.getByRole('textbox', { name: 'row' })).toHaveFocus())
})

test('never pulls the focus away once the operator does something', async () => {
  renderAt(<Page />, '/settings/general#my%20row')
  act(() => {
    screen.getByRole('textbox', { name: 'other' }).focus()
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'a' }))
  })
  act(() => screen.getByRole('button', { name: 'load' }).click())
  await act(() => Promise.resolve())
  expect(screen.getByRole('textbox', { name: 'other' })).toHaveFocus()
})

test('a malformed address is ignored', () => {
  expect(() => renderAt(<Page />, '/settings/general#%E0%A4%A')).not.toThrow()
})
