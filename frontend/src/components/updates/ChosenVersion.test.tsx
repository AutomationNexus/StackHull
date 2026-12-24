import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, test, vi } from 'vitest'
import { ApiError } from '../../api/client'
import { ChosenVersion } from './ChosenVersion'

const show = async (onInstall = vi.fn(async () => undefined), disabled = false) => {
  render(<ChosenVersion current="2.3.4" disabled={disabled} onInstall={onInstall} />)
  await userEvent.click(screen.getByText('Choose a specific version'))
  return onInstall
}
const field = () => screen.getByRole('textbox', { name: /Version/ })
const button = () => screen.getByRole('button', { name: 'Install this version' })

test('a higher version is asked about, then installed', async () => {
  const onInstall = await show()
  expect(button()).toBeDisabled()
  await userEvent.type(field(), '3.0.0{Enter}')
  const dialog = screen.getByRole('dialog', { name: 'Install StackHull 3.0.0?' })
  expect(dialog).toHaveTextContent('2.3.4 to 3.0.0. The panel restarts')
  expect(dialog).toHaveTextContent('This is a major update')
  expect(onInstall).not.toHaveBeenCalled()
  await userEvent.click(screen.getByRole('button', { name: 'Install' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(onInstall).toHaveBeenCalledWith('3.0.0')
  expect(field()).toHaveValue('')
})

test.each([['latest', /such as 1\.2\.3/], ['2.3', /such as 1\.2\.3/], ['2.3.4', /higher than 2\.3\.4/], ['2.2.9', /higher than 2\.3\.4/], ['1.9.9', /higher than 2\.3\.4/]])('%s is stopped here', async (typed, why) => {
  const onInstall = await show()
  await userEvent.type(field(), typed)
  await userEvent.click(button())
  expect(screen.getByText(why)).toBeVisible()
  expect(field()).toHaveFocus()
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(onInstall).not.toHaveBeenCalled()
})

test('a refusal stays in the dialog; Cancel keeps what was typed', async () => {
  await show(vi.fn(async () => { throw new ApiError(0, 'refused', 'there is no release 2.4.0') }))
  await userEvent.type(field(), '2.4.0')
  await userEvent.click(button())
  expect(screen.getByRole('dialog')).not.toHaveTextContent('major update')
  await userEvent.click(screen.getByRole('button', { name: 'Install' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('there is no release 2.4.0')
  await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
  expect(field()).toHaveValue('2.4.0')
})

test('off while something runs', async () => {
  await show(undefined, true)
  await userEvent.type(field(), '2.4.0')
  expect(button()).toBeDisabled()
})
