import { useId, type ReactNode } from 'react'
import { Field as UiField } from '../../../components/ui/Field'
import type { Errors } from './model'

/** The messages the API gave for one field path. */
export function Errs({ errors, at }: { errors: Errors; at: string }) {
  return <>{(errors[at] ?? []).map((m) => <p key={m} role="alert" className="field-error">{m}</p>)}</>
}

/**
 * The Field primitive keyed to an API error path: its messages become the field's error, tied to the
 * control by aria-describedby. Pass `id` when the control is not an Input/Select primitive.
 */
export function Field({ label, errors, at, help, id, children }: {
  label: string
  errors: Errors
  at: string
  help?: string
  id?: string
  children: ReactNode
}) {
  const own = useId()
  const msgs = errors[at] ?? []
  return (
    <UiField label={label} id={id ?? own} help={help} error={msgs.length > 0 ? msgs.join(' ') : undefined}>
      {children}
    </UiField>
  )
}
