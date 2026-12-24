import { useState, type FormEvent, type ReactNode } from 'react'
import { ApiError } from '../api/client'
import { Button } from './ui/Button'
import { modalProps, useModal } from './useModal'

/** Asks for a typed phrase; `onSubmit` sends it, and its failure (409, 422 ...) shows here, the dialog staying open. */
export function PhraseDialog({ title, phrase, children, confirmLabel, requireExact = false, onSubmit, onCancel }: {
  title: string
  phrase: string
  children?: ReactNode
  confirmLabel: string
  /** Keep submit disabled until the trimmed text equals the phrase (case-sensitive). */
  requireExact?: boolean
  onSubmit: (phrase: string) => Promise<void>
  onCancel: () => void
}) {
  const ref = useModal()
  const [typed, setTyped] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  async function submit(e: FormEvent) {
    e.preventDefault()
    setBusy(true)
    setError(null)
    try {
      await onSubmit(typed.trim())
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Request failed')
    }
    setBusy(false)
  }

  return (
    <dialog ref={ref} className="wide app-dialog" aria-labelledby="phrase-title" {...modalProps(busy, onCancel)}>
      <form onSubmit={(e) => void submit(e)}>
        <h2 id="phrase-title">{title}</h2>
        {children}
        <label className="phrase-field">
          {`Type "${phrase}" to confirm`}
          <input value={typed} onChange={(e) => setTyped(e.target.value)} autoComplete="off" required />
        </label>
        {error && <p role="alert">{error}</p>}
        <div className="actions">
          <Button onClick={onCancel} disabled={busy}>Cancel</Button>
          <Button type="submit" variant="danger" disabled={requireExact ? typed.trim() !== phrase : !typed.trim()} busy={busy}>{confirmLabel}</Button>
        </div>
      </form>
    </dialog>
  )
}
