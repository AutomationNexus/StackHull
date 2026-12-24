import { createContext } from 'react'

/** What a Field or a SettingRow tells the control inside it. `id` is unset in a group: its controls name themselves. */
export type FieldState = {
  id?: string
  invalid?: boolean
  describedBy?: string
  /** The element that carries the visible label. */
  labelId?: string
  /** The row already is a named group (`role="group"`), so a set of radios inside needs no second name. */
  group?: boolean
} | null

export const FieldContext = createContext<FieldState>(null)
