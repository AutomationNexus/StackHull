import { useId, type FormEvent, type ReactNode } from 'react'
import { Button } from '../ui/Button'
import { modalProps, useModal } from '../useModal'

/**
 * Add or edit one item: a form of its own in a dialog. Both the dialog and the form carry the title. The caller owns the
 * values, the request and closing after success; `error` keeps the dialog open and says why.
 */
export function FormDialog({ title, description, submitLabel, submitDisabled, busy = false, error, wide = false, onSubmit, onCancel, children }: {
  title: string
  description?: ReactNode
  /** What the button does: "Save", "Add agent". */
  submitLabel: string
  submitDisabled?: boolean
  busy?: boolean
  error?: string | null
  wide?: boolean
  onSubmit: () => void
  onCancel: () => void
  children: ReactNode
}) {
  const ref = useModal()
  const id = useId()
  const submit = (e: FormEvent) => {
    e.preventDefault()
    // In React's tree the dialog may stand inside another form.
    e.stopPropagation()
    if (!busy) onSubmit()
  }
  return (
    <dialog ref={ref} className={wide ? 'wide app-dialog' : 'app-dialog'} aria-labelledby={id} {...modalProps(busy, onCancel)}>
      <h2 id={id}>{title}</h2>
      {description != null && <p>{description}</p>}
      <form aria-labelledby={id} onSubmit={submit}>
        {children}
        {error && <p role="alert">{error}</p>}
        <div className="actions">
          <Button onClick={onCancel} disabled={busy}>Cancel</Button>
          <Button type="submit" variant="primary" busy={busy} disabled={submitDisabled}>{submitLabel}</Button>
        </div>
      </form>
    </dialog>
  )
}
