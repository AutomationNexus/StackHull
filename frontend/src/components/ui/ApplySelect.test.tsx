import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, test, vi } from 'vitest'
import { ApplySelect } from './ApplySelect'

const options = ['a', 'b', 'c'].map((v) => ({ value: v, label: v }))

test('changing the value does nothing until Apply, which is there only while the choice differs', async () => {
  const onApply = vi.fn()
  render(<ApplySelect label="Mode" value="a" options={options} onApply={onApply} />)
  const list = screen.getByRole('combobox', { name: 'Mode' })
  await userEvent.selectOptions(list, 'b')
  await userEvent.selectOptions(list, 'a')
  expect(screen.queryByRole('button')).toBeNull()
  await userEvent.selectOptions(list, 'b')
  await userEvent.selectOptions(list, 'c')
  expect(onApply).not.toHaveBeenCalled()
  await userEvent.tab()
  expect(screen.getByRole('button', { name: 'Apply: Mode' })).toHaveFocus()
  await userEvent.keyboard('{Enter}')
  expect(onApply.mock.calls).toEqual([['c']])
  // back to what is in effect until the page says otherwise, with the focus still on the control
  expect(list).toHaveValue('a')
  expect(list).toHaveFocus()
  expect(screen.queryByRole('button')).toBeNull()
})

test('while a choice is applied the next one waits', async () => {
  const onApply = vi.fn()
  render(<ApplySelect label="Mode" value="a" options={options} busy onApply={onApply} />)
  await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Mode' }), 'b')
  await userEvent.click(screen.getByRole('button', { name: 'Apply: Mode' }))
  expect(onApply).not.toHaveBeenCalled()
})

test('a choice is dropped when the value in effect moves on, and does not come back with the old one', async () => {
  const at = (value: string) => <ApplySelect label="Mode" value={value} options={options.map((o) => ({ ...o }))} onApply={vi.fn()} />
  const { rerender } = render(at('a'))
  const list = screen.getByRole('combobox', { name: 'Mode' })
  await userEvent.selectOptions(list, 'b')
  rerender(at('a')) // the same content again, as every render gives it: the choice stays
  expect(list).toHaveValue('b')
  rerender(at('c'))
  expect(list).toHaveValue('c')
  rerender(at('a'))
  expect(list).toHaveValue('a')
  expect(screen.queryByRole('button')).toBeNull()
})

test('a choice whose option is gone is dropped, so Apply never sends what the list does not show', async () => {
  const onApply = vi.fn()
  const { rerender } = render(<ApplySelect label="Mode" value="a" options={options} onApply={onApply} />)
  await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Mode' }), 'c')
  rerender(<ApplySelect label="Mode" value="a" options={options.slice(0, 2)} onApply={onApply} />)
  expect(screen.getByRole('combobox', { name: 'Mode' })).toHaveValue('a')
  expect(screen.queryByRole('button')).toBeNull()
})
