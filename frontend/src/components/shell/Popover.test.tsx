import { fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, test } from 'vitest'
import { Popover } from './Popover'

function mount() {
  render(
    <>
      <Popover id="more" label="More" icon={<i />}>{(close) => <><button>inside</button><button onClick={close}>pick</button></>}</Popover>
      <button>outside</button>
    </>,
  )
  return userEvent.click(screen.getByRole('button', { name: 'More' }))
}
const panel = () => screen.queryByRole('group', { name: 'More' })

test('the button opens and closes the panel and says which it is', async () => {
  await mount()
  const button = screen.getByRole('button', { name: 'More' })
  expect(button).toHaveAttribute('aria-expanded', 'true')
  expect(button).toHaveAttribute('aria-controls', panel()?.id)
  await userEvent.click(button)
  expect(panel()).toBeNull()
  expect(button).toHaveAttribute('aria-expanded', 'false')
})

test('Escape closes it and gives the focus back to the button', async () => {
  await mount()
  screen.getByRole('button', { name: 'inside' }).focus()
  await userEvent.keyboard('{Escape}')
  expect(panel()).toBeNull()
  expect(screen.getByRole('button', { name: 'More' })).toHaveFocus()
})

test('a press outside closes it, one inside does not', async () => {
  await mount()
  fireEvent.pointerDown(screen.getByRole('button', { name: 'inside' }))
  expect(panel()).not.toBeNull()
  fireEvent.pointerDown(document.body)
  expect(panel()).toBeNull()
})

test('the focus leaving it closes it, and stays where it went', async () => {
  await mount()
  screen.getByRole('button', { name: 'pick' }).focus()
  await userEvent.tab()
  expect(panel()).toBeNull()
  expect(screen.getByRole('button', { name: 'outside' })).toHaveFocus()
})

test('its content can close it', async () => {
  await mount()
  await userEvent.click(screen.getByRole('button', { name: 'pick' }))
  expect(panel()).toBeNull()
})

test('Escape that closes an open dialog leaves it open', async () => {
  await mount()
  const dialog = document.createElement('dialog')
  dialog.setAttribute('open', '')
  document.body.append(dialog)
  try {
    await userEvent.keyboard('{Escape}')
    expect(panel()).not.toBeNull()
  } finally {
    dialog.remove()
  }
})
