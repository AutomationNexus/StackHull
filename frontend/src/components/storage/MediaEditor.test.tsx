/* one media list: add (button or Enter) and remove report the whole new list; saving it is the page's
   (Storage.test.tsx: both lists, the answer, the field errors and the busy save). */
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { expect, test, vi } from 'vitest'
import { MediaEditor } from './MediaEditor'

function Host({ start, spy }: { start: string[]; spy: (v: string[]) => void }) {
  const [items, setItems] = useState(start)
  return <MediaEditor title="Categories" noun="category" items={items} onChange={(v) => { setItems(v); spy(v) }} />
}

test('a remove, an Enter-add and a button-add change the list', async () => {
  const spy = vi.fn()
  render(<Host start={['tv']} spy={spy} />)
  expect(screen.getByRole('list', { name: 'Categories' })).toHaveTextContent('tv')
  await userEvent.click(screen.getByRole('button', { name: 'Remove tv' }))
  expect(screen.getByText('None yet.')).toBeInTheDocument()
  await userEvent.type(screen.getByLabelText('New category'), 'movies{Enter}')
  expect(screen.getByRole('list', { name: 'Categories' })).toHaveTextContent('movies')
  expect(screen.getByLabelText('New category')).toHaveValue('')
  await userEvent.type(screen.getByLabelText('New category'), 'shows')
  await userEvent.click(screen.getByRole('button', { name: 'Add category' }))
  expect(spy.mock.calls.map(([v]) => v)).toEqual([[], ['movies'], ['movies', 'shows']])
})

test('Enter in the add field does not submit the form around it', async () => {
  const submit = vi.fn((e: { preventDefault: () => void }) => e.preventDefault())
  render(<form onSubmit={submit}><Host start={[]} spy={() => {}} /><button type="submit">Save</button></form>)
  await userEvent.type(screen.getByLabelText('New category'), 'tv{Enter}')
  expect(submit).not.toHaveBeenCalled()
})

test('a duplicate add is ignored, and a blank add does nothing', async () => {
  const spy = vi.fn()
  render(<Host start={['tv']} spy={spy} />)
  await userEvent.type(screen.getByLabelText('New category'), ' tv ')
  await userEvent.click(screen.getByRole('button', { name: 'Add category' }))
  await userEvent.click(screen.getByRole('button', { name: 'Add category' }))
  expect(screen.getAllByText('tv')).toHaveLength(1)
  expect(spy).not.toHaveBeenCalled()
})

test('after Remove the focus is on the next Remove button, and on the field when none is left', async () => {
  render(<Host start={['tv', 'movies']} spy={() => {}} />)
  await userEvent.click(screen.getByRole('button', { name: 'Remove tv' }))
  expect(screen.getByRole('button', { name: 'Remove movies' })).toHaveFocus()
  await userEvent.keyboard('{Enter}')
  expect(screen.getByLabelText('New category')).toHaveFocus()
})

test('a typed name joins the list when the field is left, once, and a blank one does not', async () => {
  const spy = vi.fn()
  render(<><Host start={['tv']} spy={spy} /><button>Elsewhere</button></>)
  await userEvent.type(screen.getByLabelText('New category'), ' movies ')
  await userEvent.click(screen.getByRole('button', { name: 'Elsewhere' }))
  expect(screen.getByRole('list', { name: 'Categories' })).toHaveTextContent('movies')
  expect(screen.getByLabelText('New category')).toHaveValue('')
  await userEvent.type(screen.getByLabelText('New category'), '  ')
  await userEvent.tab()
  expect(spy.mock.calls).toEqual([[['tv', 'movies']]])
})
