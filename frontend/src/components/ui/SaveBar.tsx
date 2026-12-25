// SaveBar: one per page, there only while something on the page is not saved. It says how much changed and what saving
// does, and it guards the way out. SettingsForm is the usual way to get one.
import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import type { SettingsFormState } from '../../hooks/useSettingsForm'
import { reveal } from '../../lib/reveal'
import { Button } from './Button'
import { LeaveGuard } from './LeaveGuard'

const NOTE_MS = 6000

export function SaveBar({ form, submit = false, saveLabel = 'Save' }: {
  form: SettingsFormState
  /** The bar stands in a `<form>` that saves on submit, so Enter in a field works too. */
  submit?: boolean
  saveLabel?: string
}) {
  const { count, dirty, unsaved, status, message } = form
  const changes = (n: number) => `${n} unsaved change${n === 1 ? '' : 's'}`
  // The bar speaks of the fields on the page; the way out also guards the edits in fields that are hidden now.
  const lost = `You have ${changes(unsaved)} on this page${unsaved > count ? `, ${unsaved - count} of them in fields that are hidden now` : ''}.`
  const stopped = status === 'failed' || status === 'invalid'
  return (
    <>
      {(dirty || status === 'saving') && (
        <div className="savebar on-deck" role="group" aria-label="Unsaved changes">
          <div className="savebar-text">
            <b>{status === 'saving' ? 'Saving…' : changes(count)}</b>
            {stopped && <small role="alert">{message}</small>}
            {form.consequence && <small>{form.consequence}</small>}
          </div>
          <Button onClick={form.discard} disabled={status === 'saving'}>Discard</Button>
          <Button variant="primary" type={submit ? 'submit' : 'button'} busy={status === 'saving'}
            onClick={submit ? undefined : () => void form.save()}>{saveLabel}</Button>
        </div>
      )}
      <SavedNote show={status === 'saved' && !dirty} text={message} />
      <LeaveGuard when={unsaved > 0 || status === 'saving'} message={lost} />
    </>
  )
}

/** The outcome, said politely and gone after a moment. The live region is there before it speaks. */
function SavedNote({ show, text }: { show: boolean; text: string }) {
  const [gone, setGone] = useState(false)
  const [was, setWas] = useState(show)
  if (was !== show) { setWas(show); setGone(false) }
  useEffect(() => {
    if (!show) return
    const t = setTimeout(() => setGone(true), NOTE_MS)
    return () => clearTimeout(t)
  }, [show])
  return <div className="saved-note" aria-live="polite">{show && !gone && <p className="alert" role="status" data-tone="ok">{text}</p>}</div>
}

/** The page's sections in one form with its save bar. Dialogs and forms of their own go outside: forms don't nest. */
export function SettingsForm({ form, label, children }: { form: SettingsFormState; label?: string; children: ReactNode }) {
  const ref = useRef<HTMLFormElement>(null)
  function onSubmit(e: FormEvent) {
    e.preventDefault()
    // The browser can't point at a field inside a closed <details>; open it first, then let the browser speak.
    const wrong = ref.current?.querySelector<HTMLInputElement>('input:invalid, select:invalid, textarea:invalid')
    if (wrong) {
      reveal(wrong)
      wrong.reportValidity()
      return
    }
    void form.save()
  }
  return (
    <form ref={ref} className="form-page" aria-label={label} noValidate onSubmit={onSubmit}>
      {children}
      <SaveBar form={form} submit />
    </form>
  )
}
