import type { InputHTMLAttributes } from 'react'
import { Input } from '../ui/Field'
import { SettingRow } from '../ui/SettingRow'

type Props = Omit<InputHTMLAttributes<HTMLInputElement>, 'onChange'> & {
  label: string
  /** The API's reason this field can't change now; set means disabled. */
  reason?: string
  /** Help shown while the field is editable; a `reason` replaces it. */
  help?: string
  /** The API's message for this field after a refused save: shown beside it, and the input is marked invalid. */
  error?: string
  onChange: (value: string) => void
}

/**
 * A text setting in one tag: a SettingRow with an Input. A read-only field is disabled and shows the API's own
 * reason as its help, which the input also announces as its description.
 */
export function Setting({ label, reason, help, error, onChange, id, ...input }: Props) {
  const locked = reason !== undefined
  return (
    <SettingRow label={label} id={id} help={reason ?? help} error={error} locked={locked}>
      <Input {...input} disabled={locked || input.disabled} onChange={(e) => onChange(e.target.value)} />
    </SettingRow>
  )
}
