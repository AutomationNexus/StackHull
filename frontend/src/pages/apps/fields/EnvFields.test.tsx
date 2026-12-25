/* the manifest-settings generator and the extra-variable rows: each control reports its own key, a reset
   is null (back to the default), and a secret's value is a write-only input. */
import { fireEvent, render, screen } from '@testing-library/react'
import { expect, test, vi } from 'vitest'
import type { Schemas } from '../../../api/client'
import type { Extra } from './model'
import { DeclaredSecrets, ExtraEnvFields, SettingsFields } from './EnvFields'

const specs = [
  { key: 'debug', label: 'Debug', type: 'bool', default: false, help: 'turn it on' },
  { key: 'mode', label: 'Mode', type: 'enum', default: 'a', choices: ['a', 'b'] },
  { key: 'count', label: 'Count', type: 'int', default: 1, min: 0, max: 9 },
] as unknown as Schemas['SettingOut'][]

test('a bool is a toggle that follows the default until touched, and resets to null', () => {
  const onChange = vi.fn()
  render(<SettingsFields specs={specs} draft={{ debug: null, mode: 'b', count: '2' }} errors={{}} onChange={onChange} />)
  const box = screen.getByRole('checkbox', { name: 'Debug' })
  expect(box).not.toBeChecked()
  fireEvent.click(box)
  expect(onChange).toHaveBeenCalledWith('debug', true)
  expect(screen.getByText('turn it on')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Reset Debug to default' })).toBeNull() // already the default
})

test('an enum offers the default and the choices, and the empty option means null', () => {
  const onChange = vi.fn()
  render(<SettingsFields specs={specs} draft={{ debug: null, mode: 'b', count: '2' }} errors={{}} onChange={onChange} />)
  const select = screen.getByLabelText('Mode')
  expect(select).toHaveValue('b')
  expect(screen.getByRole('option', { name: '(default: a)' })).toBeInTheDocument()
  fireEvent.change(select, { target: { value: '' } })
  expect(onChange).toHaveBeenCalledWith('mode', null)
  expect(screen.getByRole('button', { name: 'Reset Mode to default' })).toBeEnabled()
})

test('an int uses a number input with the schema bounds, and its reset is null', () => {
  const onChange = vi.fn()
  render(<SettingsFields specs={specs} draft={{ debug: null, mode: 'b', count: '2' }} errors={{}} onChange={onChange} />)
  const input = screen.getByLabelText('Count')
  expect(input).toHaveAttribute('type', 'number')
  expect(input).toHaveAttribute('min', '0')
  expect(input).toHaveAttribute('max', '9')
  fireEvent.change(input, { target: { value: '3' } })
  expect(onChange).toHaveBeenCalledWith('count', '3')
  fireEvent.click(screen.getByRole('button', { name: 'Reset Count to default' }))
  expect(onChange).toHaveBeenCalledWith('count', null)
})

test('a setting\'s error is tied to its control by path', () => {
  render(<SettingsFields specs={specs} draft={{ debug: null, mode: 'b', count: '2' }}
    errors={{ 'settings.count': ['Must be at most 9'] }} onChange={vi.fn()} />)
  expect(screen.getByRole('alert')).toHaveTextContent('Must be at most 9')
  expect(screen.getByLabelText('Count')).toHaveAttribute('aria-invalid', 'true')
})

test('extra rows: edit, secret toggle, remove and add all report the whole list', () => {
  const onChange = vi.fn()
  const rows: Extra[] = [{ name: 'A', secret: false, value: 'x' }, { name: 'B', secret: true }]
  render(<ExtraEnvFields rows={rows} errors={{}} onChange={onChange} />)

  fireEvent.change(screen.getAllByLabelText('Name')[0], { target: { value: 'A2' } })
  expect(onChange).toHaveBeenLastCalledWith([{ name: 'A2', secret: false, value: 'x' }, { name: 'B', secret: true }])

  fireEvent.click(screen.getAllByRole('checkbox', { name: 'Secret' })[0])
  expect(onChange).toHaveBeenLastCalledWith([{ name: 'A', secret: true, value: 'x' }, { name: 'B', secret: true }])

  const value = screen.getAllByLabelText('Value')[1]
  expect(value).toHaveAttribute('type', 'password')
  expect(value).toHaveAttribute('placeholder', '•••')
  expect(screen.getByRole('button', { name: 'Remove B' })).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Remove A' }))
  expect(onChange).toHaveBeenLastCalledWith([{ name: 'B', secret: true }])
  fireEvent.click(screen.getByRole('button', { name: 'Add variable' }))
  expect(onChange).toHaveBeenLastCalledWith([...rows, { name: '', secret: false, value: '' }])
})

test('an extra list error is a banner, and an unnamed row still has a remove name', () => {
  render(<ExtraEnvFields rows={[{ name: '', secret: false, value: '' }]} errors={{ extra_env: ['Remove the secret named A'] }} onChange={vi.fn()} />)
  expect(screen.getByRole('alert')).toHaveTextContent('Remove the secret named A')
  expect(screen.getByRole('button', { name: 'Remove variable' })).toBeInTheDocument()
})

const secrets = [
  { env: 'TRAKT_SECRET', label: 'Trakt client secret', help: 'From your Trakt API app.', set: true, plain_text: false },
  { env: 'TMDB_KEY', label: 'TMDB key', help: null, set: false, plain_text: false },
]
const plain: Extra = { name: 'A', secret: false, value: 'x' }
const trakt: Extra = { name: 'TRAKT_SECRET', secret: true, declared: true }

test('a declared secret is a write-only field that says whether it is set', () => {
  const onChange = vi.fn()
  const rows = [trakt, plain]
  render(<DeclaredSecrets secrets={secrets} rows={rows} saved={rows} errors={{}} onChange={onChange} />)
  const field = screen.getByLabelText('Trakt client secret')
  expect(field).toHaveAttribute('type', 'password')
  expect(field).toHaveValue('')
  expect(field).toHaveAccessibleDescription('From your Trakt API app. Set. Type a new value to replace it.')
  const other = screen.getByLabelText('TMDB key')
  expect(other).toHaveAccessibleDescription('Not set.')
  expect(screen.queryByRole('button', { name: 'Remove TMDB key' })).toBeNull()
  fireEvent.change(field, { target: { value: 'new' } })
  expect(onChange).toHaveBeenLastCalledWith([{ ...trakt, value: 'new' }, plain])
  fireEvent.change(other, { target: { value: 'k' } })
  expect(onChange).toHaveBeenLastCalledWith([trakt, plain, { name: 'TMDB_KEY', secret: true, declared: true, value: 'k' }])
  fireEvent.click(screen.getByRole('button', { name: 'Remove Trakt client secret' }))
  expect(onChange).toHaveBeenLastCalledWith([plain])
})

test('a removed secret can be kept after all, in its old place, and an emptied field keeps the stored value', () => {
  const onChange = vi.fn()
  const { rerender } = render(<DeclaredSecrets secrets={secrets} rows={[plain]} saved={[trakt, plain]} errors={{}} onChange={onChange} />)
  expect(screen.getByLabelText('Trakt client secret')).toHaveAccessibleDescription(/removed when you save/)
  fireEvent.click(screen.getByRole('button', { name: 'Keep Trakt client secret' }))
  expect(onChange).toHaveBeenLastCalledWith([trakt, plain])
  rerender(<DeclaredSecrets secrets={secrets} rows={[{ ...trakt, value: 'n' }, plain]} saved={[trakt, plain]} errors={{}} onChange={onChange} />)
  fireEvent.change(screen.getByLabelText('Trakt client secret'), { target: { value: '' } })
  expect(onChange).toHaveBeenLastCalledWith([trakt, plain])
})

test('a declared secret still stored as plain text says so, and an error sits on its field', () => {
  render(<DeclaredSecrets secrets={[{ ...secrets[0], plain_text: true }]} rows={[plain, trakt]} saved={[plain, trakt]}
    errors={{ 'extra_env.1.value': ['a secret value may not contain a single quote'] }} onChange={vi.fn()} />)
  const field = screen.getByLabelText('Trakt client secret')
  expect(field).toHaveAccessibleDescription(/still stored as plain text/)
  expect(field).toHaveAccessibleDescription(/another change under Options, VPN or Advanced moves .* a backslash at the end stays/) // not every save
  expect(field).toHaveAttribute('aria-invalid', 'true')
  expect(screen.getByRole('alert')).toHaveTextContent('single quote')
})

test('the free-form list leaves the declared secrets out and keeps the positions of the others', () => {
  const onChange = vi.fn()
  render(<ExtraEnvFields rows={[trakt, plain]} errors={{ 'extra_env.1.value': ['too long'] }} onChange={onChange} />)
  expect(screen.getAllByLabelText('Name')).toHaveLength(1)
  expect(screen.getByLabelText('Value')).toHaveAttribute('aria-invalid', 'true')
  fireEvent.click(screen.getByRole('button', { name: 'Remove A' }))
  expect(onChange).toHaveBeenLastCalledWith([trakt])
})
