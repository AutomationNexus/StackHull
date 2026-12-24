// SettingRow: one setting as a line. Label and help left, the control right; it marks an edit that is not saved yet and
// offers the way back to the default. The control inside takes its id, description and error from here.
import { useId, type ReactNode } from 'react'
import { Button } from './Button'
import { FieldContext } from './fieldContext'
import { RotateCcw } from './icons'

export function SettingRow({ label, id, help, error, changed = false, isDefault, onReset, wide = false, group = false, locked = false, children }: {
  label: string
  /** The control's id, also the target of a search hit (`/settings/general#timezone`). */
  id?: string
  help?: ReactNode
  error?: string
  /** Edited and not saved yet. */
  changed?: boolean
  /** False shows the reset button; leave it out when the setting has no default. */
  isDefault?: boolean
  onReset?: () => void
  /** The control goes under the text, over the full width: choice cards, a list, a textarea. */
  wide?: boolean
  /** The row holds several controls, choice cards or a fixed value: it becomes a named group. */
  group?: boolean
  /** The value can't change now; `help` says why. */
  locked?: boolean
  children: ReactNode
}) {
  const auto = useId()
  const control = id ?? auto
  const labelId = `${control}-label`
  const helpId = help ? `${control}-help` : undefined
  const errorId = error ? `${control}-error` : undefined
  const describedBy = [helpId, errorId].filter(Boolean).join(' ') || undefined
  return (
    <FieldContext.Provider value={{ id: group ? undefined : control, invalid: Boolean(error), describedBy, labelId, group }}>
      <div className="set" data-wide={wide || undefined} data-locked={locked || undefined} data-changed={changed || undefined}>
        <div className="set-text">
          <div className="set-label">
            {group ? <span id={labelId}>{label}</span> : <label id={labelId} htmlFor={control}>{label}</label>}
            {changed && <span className="set-changed">Changed</span>}
          </div>
          {help && <p className="field-help" id={helpId}>{help}</p>}
        </div>
        <div className="set-control" {...(group ? { id: control, role: 'group', 'aria-labelledby': labelId, 'aria-describedby': describedBy } : {})}>
          {children}
          {onReset && isDefault === false && (
            <Button size="sm" variant="ghost" className="set-reset" icon={<RotateCcw />} title="Back to default"
              aria-label={`Reset ${label} to default`} onClick={onReset} />
          )}
        </div>
        {error && <p className="field-error" id={errorId} role="alert">{error}</p>}
      </div>
    </FieldContext.Provider>
  )
}
