/* CopyButton: copies its text, names what it copied in its label, and says whether it worked in a live region
   that is already mounted before it speaks. */
import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import { CopyButton } from './CopyButton'

afterEach(() => vi.unstubAllGlobals())

test('the live region is there, empty, before anything is copied', () => {
  render(<CopyButton text="hull doctor" label="Copy command: hull doctor" />)
  expect(screen.getByRole('button', { name: 'Copy command: hull doctor' })).toHaveTextContent('Copy')
  expect(screen.getByRole('status')).toBeEmptyDOMElement()
})

test('Copy writes the text to the clipboard and says so', async () => {
  const writeText = vi.fn(async () => undefined)
  vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } })
  render(<CopyButton text="hull doctor" label="Copy command: hull doctor" />)
  fireEvent.click(screen.getByRole('button', { name: 'Copy command: hull doctor' }))
  expect(await screen.findByText('Copied.')).toBeInTheDocument()
  expect(writeText).toHaveBeenCalledWith('hull doctor')
})

test('a clipboard that refuses says to copy by hand', async () => {
  vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText: vi.fn(async () => { throw new Error('denied') }) } })
  render(<CopyButton text="hull doctor" label="Copy command: hull doctor" />)
  fireEvent.click(screen.getByRole('button', { name: 'Copy command: hull doctor' }))
  expect(await screen.findByText('Could not copy; select the text and copy it by hand.')).toBeInTheDocument()
  expect(screen.queryByText('Copied.')).not.toBeInTheDocument()
})
