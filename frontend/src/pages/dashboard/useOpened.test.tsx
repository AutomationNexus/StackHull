/* The content behind a disclosure is asked for on the first opening, and stays once it was. */
import { act, render, screen } from '@testing-library/react'
import { expect, test } from 'vitest'
import { useOpened } from './useOpened'

function Probe() {
  const { ref, opened } = useOpened()
  return <div ref={ref}><details><summary>More</summary>{opened && <p>Inside</p>}</details></div>
}
/** jsdom sends no `toggle` for a click on the summary; a browser sends one that does not bubble. */
const toggle = (details: HTMLDetailsElement, open: boolean) => act(() => {
  details.open = open
  details.dispatchEvent(new Event('toggle'))
})

test('nothing until it is opened, and still there after it is closed again', () => {
  const { container } = render(<Probe />)
  const details = container.querySelector('details')!
  toggle(details, false)
  expect(screen.queryByText('Inside')).toBeNull()
  toggle(details, true)
  expect(screen.getByText('Inside')).toBeInTheDocument()
  toggle(details, false)
  expect(screen.getByText('Inside')).toBeInTheDocument()
})
