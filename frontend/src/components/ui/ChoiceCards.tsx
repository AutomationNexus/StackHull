// ChoiceCards: native radios as cards, each with a line that says what the choice does. For two to six options that need
// an explanation; a short list of plain names is a Select or a Segmented control.
import { useContext, useId, type ReactNode } from 'react'
import { FieldContext } from './fieldContext'

export interface Choice<T extends string> {
  value: T
  label: string
  help?: ReactNode
  disabled?: boolean
}

export function ChoiceCards<T extends string>({ label, value, options, onChange, disabled = false }: {
  /** The group's name. Left out inside a SettingRow with `group`, which already names it. */
  label?: string
  value: T | null
  options: readonly Choice<T>[]
  onChange: (value: T) => void
  disabled?: boolean
}) {
  const id = useId()
  const row = useContext(FieldContext)
  const named = row?.group ? {} : { role: 'radiogroup', 'aria-label': label }
  return (
    <div className="choice-cards" {...named}>
      {options.map((o) => (
        <label key={o.value} className="choice-card">
          <input type="radio" name={id} value={o.value} checked={o.value === value} disabled={disabled || o.disabled}
            aria-labelledby={`${id}-${o.value}`} aria-describedby={o.help ? `${id}-${o.value}-help` : undefined}
            onChange={() => onChange(o.value)} />
          <span className="choice-card-title" id={`${id}-${o.value}`}>{o.label}</span>
          {o.help && <span className="choice-card-help" id={`${id}-${o.value}-help`}>{o.help}</span>}
        </label>
      ))}
    </div>
  )
}
