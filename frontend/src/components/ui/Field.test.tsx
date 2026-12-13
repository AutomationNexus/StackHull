import { render, screen } from '@testing-library/react'
import { expect, test } from 'vitest'
import { Field, Input } from './Field'

test('ties the label, the help and the error to the control', () => {
  render(
    <Field label="Subnet" id="subnet" help="A CIDR prefix." error="10.89.0.0/33 is not a valid prefix.">
      <Input />
    </Field>,
  )
  const input = screen.getByLabelText('Subnet')
  expect(input).toHaveAttribute('aria-invalid', 'true')
  expect(input).toHaveAttribute('aria-describedby', 'subnet-help subnet-error')
  expect(screen.getByRole('alert')).toHaveTextContent('10.89.0.0/33 is not a valid prefix.')
})

test('a valid field carries no invalid state', () => {
  render(<Field label="Config root" id="root" help="Where app data lives."><Input defaultValue="/srv/hull" /></Field>)
  const input = screen.getByLabelText('Config root')
  expect(input).not.toHaveAttribute('aria-invalid')
  expect(input).toHaveAttribute('aria-describedby', 'root-help')
})
