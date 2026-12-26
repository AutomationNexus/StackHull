// ConfirmDialog: one question with a clear verb on the button. The dialog stays open while the action runs and shows why
// it failed; it can't be closed before that. For something that can't be undone at all, `phrase` asks for a typed word first.
import { useId, useState, type ReactNode } from 'react'
import { describeError } from '../../api/client'
import { PhraseDialog } from '../PhraseDialog'
import { modalProps, useModal } from '../useModal'
import { Button } from './Button'

export function ConfirmDialog({ title, children, confirmLabel, cancelLabel = 'Cancel', tone = 'danger', phrase, confirmDisabled = false, onConfirm, onCancel }: {
  /** The question: "Remove this channel?" */
  title: string
  /** What happens, and what is kept. */
  children?: ReactNode
  /** The action itself, never "OK": "Remove channel". */
  confirmLabel: string
  cancelLabel?: string
  tone?: 'danger' | 'primary'
  phrase?: string
  /** The action cannot run yet, or not at all; the children say why. */
  confirmDisabled?: boolean
  /** A rejected promise keeps the dialog open and shows its message; closing after success is the caller's. */
  onConfirm: () => void | Promise<void>
  onCancel: () => void
}) {
  if (phrase !== undefined) {
    return (
      <PhraseDialog title={title} phrase={phrase} confirmLabel={confirmLabel} requireExact onSubmit={async () => { await onConfirm() }} onCancel={onCancel}>
        {children}
      </PhraseDialog>
    )
  }
  return <Question {...{ title, children, confirmLabel, cancelLabel, tone, confirmDisabled, onConfirm, onCancel }} />
}

function Question({ title, children, confirmLabel, cancelLabel, tone, confirmDisabled, onConfirm, onCancel }: {
  title: string
  children?: ReactNode
  confirmLabel: string
  cancelLabel: string
  tone: 'danger' | 'primary'
  confirmDisabled: boolean
  onConfirm: () => void | Promise<void>
  onCancel: () => void
}) {
  const ref = useModal()
  const id = useId()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function confirm() {
    setBusy(true)
    setError(null)
    try {
      await onConfirm()
      setBusy(false)
    } catch (e) {
      setError(describeError(e))
      setBusy(false)
    }
  }

  return (
    <dialog ref={ref} className="app-dialog" aria-labelledby={id} {...modalProps(busy, onCancel)}>
      <h2 id={id}>{title}</h2>
      {typeof children === 'string' ? <p>{children}</p> : children}
      {error && <p role="alert">{error}</p>}
      <div className="actions">
        <Button onClick={onCancel} disabled={busy}>{cancelLabel}</Button>
        <Button variant={tone} busy={busy} disabled={confirmDisabled} onClick={() => void confirm()}>{confirmLabel}</Button>
      </div>
    </dialog>
  )
}
