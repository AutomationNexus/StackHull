// ApplySelect: a drop-down list whose choice takes effect only with Apply. Arrow keys change the value of a closed list
// on many systems, so a list that acts on every change acts on values nobody chose.
import { useRef, useState } from 'react'
import { Button } from './Button'
import { Select } from './Field'

export function ApplySelect({ label, value, options, disabled, busy = false, onApply }: {
  /** Names the list; the button is "Apply: <label>". */
  label: string
  /** What is in effect. The list goes back to it with Apply, so it never shows a choice that was refused. */
  value: string
  options: readonly { value: string; label: string }[]
  disabled?: boolean
  /** A choice is being applied: the button waits. */
  busy?: boolean
  onApply: (value: string) => void
}) {
  const list = useRef<HTMLSelectElement>(null)
  const [picked, setPicked] = useState<string | null>(null)
  // A choice was made against what was in effect and on offer then. When either changes it is dropped: it must not come
  // back later, nor be sent while the list, without that option, shows something else.
  const offer = JSON.stringify([value, ...options.map((o) => o.value)])
  const [seen, setSeen] = useState(offer)
  if (seen !== offer) {
    setSeen(offer)
    setPicked(null)
  }
  const choice = picked ?? value
  const apply = () => {
    list.current?.focus() // the button is about to go away
    setPicked(null)
    onApply(choice)
  }
  return (
    <span className="apply-select">
      <Select ref={list} aria-label={label} options={options} value={choice} disabled={disabled}
        onChange={(e) => setPicked(e.target.value === value ? null : e.target.value)} />
      {choice !== value && (
        <Button size="sm" variant="primary" disabled={disabled} busy={busy} aria-label={`Apply: ${label}`} onClick={apply}>Apply</Button>
      )}
    </span>
  )
}
