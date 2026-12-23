import { useState } from 'react'
import { ApiError, describeError, post, type Schemas } from '../../api/client'
import { FormDialog } from '../settings/FormDialog'
import { Field, Input } from '../ui/Field'
import { fieldErrors } from '../updates/digest'

/** Why an encrypted set was refused (`detail.encrypted` of the 409), or `undefined` for any other error. */
export function keyProblem(e: unknown): 'key_required' | 'wrong_key' | undefined {
  const why = e instanceof ApiError && e.code === 'conflict' ? e.detail?.encrypted : undefined
  return why === 'key_required' || why === 'wrong_key' ? why : undefined
}

/** Verify a set this host has no key for. The recovery key lives in this dialog's state only and is cleared after each try. */
export function VerifyKeyDialog({ setId, onStarted, onCancel }: {
  setId: string
  onStarted: (jobId: number) => void
  onCancel: () => void
}) {
  const [key, setKey] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  async function submit() {
    const sent = key.trim()
    setKey('')
    setBusy(true)
    setError(null)
    try {
      const r = await post<Schemas['JobAccepted']>(`/api/backups/${setId}/verify`, { recovery_key: sent })
      onStarted(r.job_id)
    } catch (e) {
      setError(keyProblem(e) ? 'That recovery key does not match this set.' : fieldErrors(e).recovery_key ?? describeError(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <FormDialog title={`Verify ${setId}`} submitLabel="Verify" submitDisabled={!key.trim()} busy={busy} error={error}
      description="This set was encrypted with a key this host doesn't have. Enter its recovery key to read it back. The key is not stored."
      onSubmit={() => void submit()} onCancel={onCancel}>
      <Field label="Recovery key" id="verify-key">
        <Input type="password" autoComplete="off" value={key} onChange={(e) => setKey(e.target.value)} />
      </Field>
    </FormDialog>
  )
}
