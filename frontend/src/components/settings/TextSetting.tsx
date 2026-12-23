import type { InputHTMLAttributes, ReactNode } from 'react'
import { Input } from '../ui/Field'
import { LockedValue } from '../ui/LockedValue'
import { SettingRow } from '../ui/SettingRow'

type Props = Omit<InputHTMLAttributes<HTMLInputElement>, 'onChange' | 'value'> & {
  label: string
  value: string
  onChange: (value: string) => void
  /** Why the API won't take a change now: the value is then text with a lock, not a greyed-out field. */
  reason?: string
  help?: ReactNode
  unit?: string
  /** What an empty locked value reads. */
  empty?: string
  /** From `form.row(key)`. */
  error?: string
  changed?: boolean
  isDefault?: boolean
  onReset?: () => void
}

/** One text or number setting of a page with a save bar: `<TextSetting label="Time zone" {...form.row('timezone')} … />`. */
export function TextSetting({ label, id, value, onChange, reason, help, unit, empty = 'not set', error, changed, isDefault, onReset, ...input }: Props) {
  if (reason !== undefined) {
    return (
      <SettingRow label={label} id={id} help={reason} error={error} group locked>
        <LockedValue>{value ? `${value}${unit ? ` ${unit}` : ''}` : empty}</LockedValue>
      </SettingRow>
    )
  }
  return (
    <SettingRow label={label} id={id} help={help} error={error} changed={changed} isDefault={isDefault} onReset={onReset}>
      <Input {...input} unit={unit} value={value} onChange={(e) => onChange(e.target.value)} />
    </SettingRow>
  )
}
