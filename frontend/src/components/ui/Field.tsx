// Field / Input / Select / Toggle: the label is tied by htmlFor, and an error sets
// aria-invalid plus aria-describedby on the control inside the Field. Each control also works alone.
import { useContext, useId, useState } from 'react'
import type { InputHTMLAttributes, ReactNode, Ref, SelectHTMLAttributes } from 'react'
import { Button } from './Button'
import { CopyButton } from './CopyButton'
import { FieldContext } from './fieldContext'
import { Eye, EyeOff } from './icons'

export function Field({ label, id, help, error, children }: {
  label: string
  id: string
  help?: string
  error?: string
  children: ReactNode
}) {
  const helpId = help ? `${id}-help` : undefined
  const errorId = error ? `${id}-error` : undefined
  const describedBy = [helpId, errorId].filter(Boolean).join(' ') || undefined
  return (
    <FieldContext.Provider value={{ id, invalid: Boolean(error), describedBy }}>
      <div className="field">
        <label htmlFor={id}>{label}</label>
        {children}
        {help && <p className="field-help" id={helpId}>{help}</p>}
        {error && <p className="field-error" id={errorId} role="alert">{error}</p>}
      </div>
    </FieldContext.Provider>
  )
}

export function Input({ id, invalid, unit, reveal, copy, error, 'aria-describedby': describedBy, ...rest }: InputHTMLAttributes<HTMLInputElement> & {
  invalid?: boolean
  /** Shown inside the field, at its end: `MB`, `days`. Read out with the description. */
  unit?: string
  /** A secret that can be shown: what it is, for the button's name ("Show API key"). Starts hidden. */
  reveal?: string
  /** Adds a Copy button; the value is its accessible name ("Copy API key"). */
  copy?: string
  /** An error of this input alone, for one that stands outside a Field. */
  error?: string
  ref?: Ref<HTMLInputElement> // React 19: a ref is a prop, and `rest` carries it to the <input>
}) {
  const field = useContext(FieldContext)
  const auto = useId()
  const [shown, setShown] = useState(false)
  const own = [field?.describedBy ?? describedBy, unit && `${auto}-unit`, error && `${auto}-error`].filter(Boolean).join(' ')
  const input = (
    <input {...rest} type={reveal ? (shown ? 'text' : 'password') : rest.type} id={id ?? field?.id}
      aria-invalid={(invalid ?? (error ? true : field?.invalid)) || undefined} aria-describedby={own || undefined} />
  )
  if (!unit && !reveal && !copy && !error) return input
  return (
    <span className="input-box">
      <span className="input-wrap" data-unit={unit ? '' : undefined} data-reveal={reveal ? '' : undefined}>
        {input}
        {unit && <span className="input-unit" id={`${auto}-unit`}>{unit}</span>}
        {reveal && (
          <Button variant="ghost" size="sm" className="input-reveal" icon={shown ? <EyeOff /> : <Eye />}
            aria-label={`${shown ? 'Hide' : 'Show'} ${reveal}`} onClick={() => setShown(!shown)} />
        )}
      </span>
      {copy && <CopyButton text={String(rest.value ?? '')} label={copy} />}
      {error && <span className="field-error" id={`${auto}-error`} role="alert">{error}</span>}
    </span>
  )
}

export function Select({ id, invalid, options, 'aria-describedby': describedBy, ...rest }: SelectHTMLAttributes<HTMLSelectElement> & {
  invalid?: boolean
  options: readonly { value: string; label: string; disabled?: boolean }[]
  ref?: Ref<HTMLSelectElement>
}) {
  const field = useContext(FieldContext)
  return (
    <select {...rest} id={id ?? field?.id} aria-invalid={(invalid ?? field?.invalid) || undefined}
      aria-describedby={field?.describedBy ?? describedBy}>
      {options.map((o) => <option key={o.value} value={o.value} disabled={o.disabled}>{o.label}</option>)}
    </select>
  )
}

/** With `label` it is a switch with its text; without, it takes its name from the Field or SettingRow around it. */
export function Toggle({ label, id, 'aria-describedby': describedBy, ...rest }: InputHTMLAttributes<HTMLInputElement> & { label?: string }) {
  const field = useContext(FieldContext)
  if (label === undefined) {
    return (
      <span className="toggle">
        <input type="checkbox" {...rest} id={id ?? field?.id} aria-invalid={field?.invalid || undefined}
          aria-describedby={field?.describedBy ?? describedBy} />
      </span>
    )
  }
  return (
    <label className="toggle">
      <input type="checkbox" id={id} aria-describedby={describedBy} {...rest} />
      {label}
    </label>
  )
}
