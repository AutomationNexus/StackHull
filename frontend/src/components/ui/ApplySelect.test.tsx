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
