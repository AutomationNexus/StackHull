// LockedValue: a value that can't be changed here, as text with a lock. Use it in a SettingRow with `group` and `locked`.
import type { ReactNode } from 'react'
import { Lock } from './icons'

export function LockedValue({ children, reason }: {
  children: ReactNode
  /** Why it is locked, for a value outside a SettingRow (a row says it in its help). */
  reason?: string
}) {
  return (
    <span className="locked-value">
      <Lock size={15} />
      <span>{children}<span className="sr-only"> (locked)</span>{reason && <span className="field-help"> {reason}</span>}</span>
    </span>
  )
}
