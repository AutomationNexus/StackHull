import { useId, useRef, useState } from 'react'
import { focusAfterRemove } from '../../lib/focusAfterRemove'
import { Button } from '../ui/Button'
import { Input } from '../ui/Field'

/**
 * One list of folder names (torrent categories, media libraries): each with its remove button, and a field to add one.
 * It only edits; the page's save bar saves. A typed name joins the list with Add, with Enter, or when the field is
 * left, so it can't be forgotten on the way to Save. Adding a name twice does nothing.
 */
export function MediaEditor({ title, noun, items, onChange }: {
  title: string
  /** One item, for the labels: "New category", "Add category". */
  noun: string
  items: readonly string[]
  onChange: (items: string[]) => void
}) {
  const [draft, setDraft] = useState('')
  const id = useId()
  const field = useRef<HTMLInputElement>(null)
  const add = () => {
    const name = draft.trim()
    if (name && !items.includes(name)) onChange([...items, name])
    setDraft('')
  }
  return (
    <div className="media-list">
      <ul className="media-names" aria-label={title}>
        {items.length === 0 && <li className="muted">None yet.</li>}
        {items.map((x) => (
          <li key={x}>
            <span className="row-name">{x}</span>
            <Button size="sm" variant="ghost" aria-label={`Remove ${x}`}
              onClick={(e) => { focusAfterRemove(e.currentTarget, field.current); onChange(items.filter((i) => i !== x)) }}>Remove</Button>
          </li>
        ))}
      </ul>
      <div className="add-row">
        <label htmlFor={id}>{`New ${noun}`}</label>
        <Input ref={field} id={id} value={draft} autoCapitalize="off" spellCheck={false} onChange={(e) => setDraft(e.target.value)}
          onBlur={add}
          onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); add() } }} />
        <Button aria-label={`Add ${noun}`} onMouseDown={(e) => e.preventDefault()} onClick={add}>Add</Button>
      </div>
    </div>
  )
}
