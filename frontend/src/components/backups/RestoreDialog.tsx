import { useState } from 'react'
import { ApiError, post, type Schemas } from '../../api/client'
import { when } from '../../lib/time'
import { bytes } from '../../pages/system/format'
import { Button } from '../ui/Button'
import { Field, Input, Select } from '../ui/Field'
import { fieldErrors } from '../updates/digest'
import { modalProps, useModal } from '../useModal'
import { keyProblem } from './keyProblem'

type Preview = Schemas['RestorePreview']

/** Restore one app from a set: preview, then (after a re-auth) apply. The recovery key lives only in this component's state. */
export function RestoreDialog({ set, onClose, onStarted }: {
  set: Schemas['BackupOut']
  onClose: () => void
  onStarted: (jobId: number) => void
}) {
  const ref = useModal()
  const apps = set.apps ?? []
  const [app, setApp] = useState(apps[0] ?? '')
  // kept with what it is about: it shows only for that app and set, and Apply restores exactly those
  const [looked, setLooked] = useState<{ app: string; set: string; preview: Preview } | null>(null)
  const preview = looked?.app === app && looked.set === set.id ? looked.preview : null
  const [key, setKey] = useState('')
  const [needKey, setNeedKey] = useState(false)
  const [busy, setBusy] = useState(false)
  const [applying, setApplying] = useState(false) // a preview can be left, an apply can't
  const [message, setMessage] = useState<string | null>(null)

  async function call<T>(path: string, of: { app: string; set: string }): Promise<T | null> {
    setBusy(true)
    setMessage(null)
    const sent = key.trim()
    try {
      return await post<T>(`/api/backups/${of.set}/restore/${path}`, { app: of.app, recovery_key: sent || null })
    } catch (e) {
      const why = keyProblem(e)
      if (why) {
        setNeedKey(true)
        setMessage(why === 'wrong_key' ? 'That recovery key does not match this set.' : 'This set is encrypted: enter its recovery key.')
        setKey('')
      } else {
        setMessage(fieldErrors(e).recovery_key ?? (e instanceof ApiError ? e.message : 'Request failed'))
      }
      return null
    } finally {
      setBusy(false)
    }
  }
  const runPreview = async () => {
    const of = { app, set: set.id }
    const found = await call<Preview>('preview', of)
    setLooked(found && { ...of, preview: found })
  }
  const apply = async () => {
    if (!looked) return
    setApplying(true)
    const r = await call<Schemas['JobAccepted']>('apply', looked)
    setApplying(false)
    if (r) {
      setKey('')
      onStarted(r.job_id)
    }
  }

  const needsKey = needKey && !key.trim()
  return (
    <dialog ref={ref} className="wide app-dialog" aria-label={`Restore from ${set.id}`} {...modalProps(applying, onClose)}>
      <h2>{`Restore from ${set.id}`}</h2>
      <p>Preview first: it checks the archive and shows what would change. Nothing is touched until you apply.</p>
      <Field label="App" id="restore-app">
        <Select value={app} disabled={busy} options={apps.map((a) => ({ value: a, label: a }))} onChange={(e) => setApp(e.target.value)} />
      </Field>
      {needKey && (
        <Field label="Recovery key" id="restore-key">
          <Input type="password" autoComplete="off" value={key} onChange={(e) => setKey(e.target.value)} />
        </Field>
      )}
      {message && <p role="alert">{message}</p>}
      {busy && <p role="status" data-tone="neutral">Working...</p>}
      {preview && (
        <section aria-label="Restore preview">
          <p role="note">
            {`Applying replaces the config folder of ${app}, with the app's own settings and data in it, by the copy from ${when(set.started_at)}. `}
            {'The folder as it is now is deleted: everything that changed since that copy is lost'}
            {preview.excluded.length > 0 ? ', except in the excluded paths below. ' : '. '}
            To keep it, run a backup first.
          </p>
          <p>{`Archive ${preview.archive}: checksum ${preview.sha256_ok ? 'ok' : 'FAILED'}, ${bytes(preview.size)}, ${bytes(preview.free)} free.`}</p>
          {/* The set's own flag and key id; a differing live key is the API's warning below. */}
          <p>{preview.encrypted
            ? `Encrypted with backup key ${preview.key_id ?? 'unknown'}.`
            : 'Stored unencrypted; no recovery key is needed.'}</p>
          <p>{`Excluded paths: ${preview.excluded.join(', ') || 'none'}`}</p>
          <p>{`Restarts: ${preview.restarts.join(', ') || 'none'}`}</p>
          <p>{`Rotated secrets: ${preview.rotated_secrets.join(', ') || 'none'}`}</p>
          <ul aria-label="Images">
            {Object.keys(preview.images_backup).map((c) => (
              <li key={c}>{`${c}: now ${preview.images_now[c] ?? 'none'}, backup ${preview.images_backup[c] ?? 'none'}`}</li>
            ))}
          </ul>
          {preview.warnings.map((w) => <p key={w} role="note">{w}</p>)}
        </section>
      )}
      <div className="actions">
        <Button onClick={onClose} disabled={applying}>Cancel</Button>
        <Button disabled={busy || !app || needsKey} onClick={() => void runPreview()}>Preview</Button>
        <Button variant="primary" disabled={busy || !preview?.sha256_ok || needsKey} onClick={() => void apply()}>Apply restore</Button>
      </div>
    </dialog>
  )
}
