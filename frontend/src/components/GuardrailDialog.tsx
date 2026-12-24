import { useState } from 'react'
import type { Schemas } from '../api/client'
import { Button } from './ui/Button'
import { modalProps, useModal } from './useModal'

/**
 * The guardrails a custom app triggered, one checkbox each (there is no "accept all", S12).
 * Confirm stays off until every box is ticked, then hands back exactly the ticked ids.
 */
export function GuardrailDialog({ guardrails, busy = false, onCancel, onConfirm }: {
  guardrails: Schemas['Guardrail'][]
  busy?: boolean
  onCancel: () => void
  onConfirm: (ids: string[]) => void
}) {
  const ref = useModal()
  const [ticked, setTicked] = useState<string[]>([])
  const all = guardrails.every((g) => ticked.includes(g.id))
  const toggle = (id: string) => setTicked((t) => (t.includes(id) ? t.filter((x) => x !== id) : [...t, id]))

  return (
    <dialog ref={ref} className="wide app-dialog" aria-label="Confirm guardrails" {...modalProps(busy, onCancel)}>
      <h2>Confirm each risk</h2>
      <p>Nothing is saved until you confirm every item below.</p>
      <ul className="guardrails">
        {guardrails.map((g) => (
          <li key={g.id}>
            <label>
              <input type="checkbox" checked={ticked.includes(g.id)} onChange={() => toggle(g.id)} />
              {` ${g.id}`}
            </label>
            <p>{g.detail}</p>
            <p role="note" className="field-help">{g.risk}</p>
          </li>
        ))}
      </ul>
      <div className="actions">
        <Button onClick={onCancel} disabled={busy}>Cancel</Button>
        <Button variant="primary" disabled={!all} busy={busy} onClick={() => onConfirm(guardrails.map((g) => g.id).filter((id) => ticked.includes(id)))}>
          Confirm and save
        </Button>
      </div>
    </dialog>
  )
}
