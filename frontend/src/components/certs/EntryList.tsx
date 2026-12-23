import { useState, type ReactNode } from 'react'
import { Button } from '../ui/Button'
import { Input } from '../ui/Field'
import { SettingRow } from '../ui/SettingRow'
import type { Checked } from './addresses'

/** The API's own bound for the edge's address and host lists. */
export const MAX_ENTRIES = 16

/**
 * A setting that is a list of addresses or host names, edited in place and saved by the page's save bar. A typed entry
 * joins the list with Add, with Enter, or when the field is left, so it can't be forgotten on the way to Save. One
 * that can't join is reported through `onProblem`, which the page uses to hold the save back.
 */
export function EntryList({ label, id, noun, empty, placeholder, help, values, check, locked, error, changed, onChange, onProblem }: {
  label: string
  id: string
  /** What one entry is called: "panel proxy". */
  noun: string
  empty?: string
  placeholder: string
  help: ReactNode
  values: string[]
  check: (raw: string) => Checked
  locked?: boolean
  error?: string
  changed?: boolean
  onChange: (values: string[]) => void
  onProblem?: (problem: string | null) => void
}) {
  const [draft, setDraft] = useState('')
  const [problem, setProblem] = useState<string | null>(null)
  const report = (p: string | null) => {
    setProblem(p)
    onProblem?.(p)
  }

  function add() {
    const r = check(draft) // nothing typed gets the same "what to enter" message as a wrong entry
    if ('error' in r) return report(r.error)
    if (values.includes(r.value)) return report(`${r.value} is already in the list.`)
    if (values.length >= MAX_ENTRIES) return report(`At most ${MAX_ENTRIES} entries.`)
    onChange([...values, r.value])
    setDraft('')
    report(null)
  }

  const shown = problem ?? error
  return (
    <SettingRow label={label} id={id} group wide help={help} error={shown} changed={changed} locked={locked}>
      <div className="stack">
        <ul className="compact-rows" aria-label={label}>
          {values.length === 0 && <li className="muted">{empty ?? `No ${noun} is set.`}</li>}
          {values.map((x) => (
            <li key={x}>
              <span className="row-name row-detail">{x}</span>
              <Button size="sm" variant="ghost" aria-label={`Remove ${x}`} disabled={locked}
                onClick={() => { onChange(values.filter((i) => i !== x)); report(null) }}>
                Remove
              </Button>
            </li>
          ))}
        </ul>
        <div className="add-row">
          <label htmlFor={`${id}-new`}>{`New ${noun}`}</label>
          <Input id={`${id}-new`} value={draft} placeholder={placeholder} disabled={locked} invalid={Boolean(shown)}
            autoComplete="off" spellCheck={false} aria-describedby={shown ? `${id}-help ${id}-error` : `${id}-help`}
            onChange={(e) => { setDraft(e.target.value); report(null) }}
            onBlur={() => { if (draft.trim()) add() }}
            onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); add() } }} />
          <Button size="sm" aria-label={`Add ${noun}`} disabled={locked}
            onMouseDown={(e) => e.preventDefault()} onClick={add}>Add</Button>
        </div>
      </div>
    </SettingRow>
  )
}
