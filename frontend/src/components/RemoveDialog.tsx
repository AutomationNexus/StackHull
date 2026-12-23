import { useState } from 'react'
import { describeError, post, type Schemas } from '../api/client'
import { Button } from './ui/Button'
import { modalProps, useModal } from './useModal'

type Ref = { kind?: string; id?: string; name?: string }
type Link = { link_id?: number; consumer?: string; provider?: string; capability?: string; managed_refs?: Ref[] }

/** What a remove deletes in other apps, releases and keeps; Confirm queues `app.remove`. */
export function RemoveDialog({ preview, name, onClose, onStarted }: {
  preview: Schemas['RemovePreview']
  name: string
  onClose: () => void
  onStarted: (jobId: number) => void
}) {
  const ref = useModal()
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const links = preview.links as Link[]
  const releases = preview.releases as { ports?: string[]; addresses?: string[] }
  const released = [...(releases.ports ?? []), ...(releases.addresses ?? [])]

  async function confirm() {
    setBusy(true)
    setError(null)
    try {
      onStarted((await post<Schemas['JobAccepted']>(`/api/apps/${preview.app}/remove`)).job_id)
    } catch (err) {
      setError(describeError(err))
      setBusy(false)
    }
  }

  return (
    <dialog ref={ref} className="wide app-dialog" aria-label="Remove summary" {...modalProps(busy, onClose)}>
      <h2>{`Remove ${name}`}</h2>
      <ul>{preview.lines.map((l) => <li key={l}>{l}</li>)}</ul>
      {preview.required_by.length > 0 && <p role="alert">Required by: {preview.required_by.join(', ')}</p>}

      <h3>Entries deleted in other apps</h3>
      {links.every((l) => !l.managed_refs?.length) && <p>None. Entries you made yourself are never touched.</p>}
      <ul>
        {links.flatMap((l) => (l.managed_refs ?? []).map((r) => (
          <li key={`${l.link_id}-${r.kind}-${r.id}`}>
            {`${r.kind} "${r.name}" in ${l.consumer === preview.app ? l.provider : l.consumer} (${l.capability})`}
          </li>
        )))}
      </ul>

      <h3>Released</h3>
      {released.length === 0 && <p>No ports or addresses.</p>}
      <ul>{released.map((r) => <li key={r}>{r}</li>)}</ul>
      {preview.keeps && <p>{preview.keeps.charAt(0).toUpperCase() + preview.keeps.slice(1)}.</p>}

      {error && <p role="alert">{error}</p>}
      <div className="actions">
        <Button onClick={onClose} disabled={busy}>Cancel</Button>
        <Button variant="danger" busy={busy} onClick={() => void confirm()}>Confirm remove</Button>
      </div>
    </dialog>
  )
}
