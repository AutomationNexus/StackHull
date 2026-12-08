import { useState, type FormEvent } from 'react'
import { ApiError, post, type Schemas } from '../api/client'
import { useApi } from '../api/useApi'
import { Button } from './ui/Button'
import { Field, Input } from './ui/Field'
import { useModal } from './useModal'

/**
 * Confirms the admin password; `onDone(true)` after success, `onDone(false)` on Cancel.
 *
 * Once TOTP is on the server wants a code with the password. `GET /api/auth/session` says whether
 * it is (`totp_enabled`); the field appears only then. The consumer contract (`onDone`, and the API
 * client's 403 reauth_required retry) is unchanged.
 */
export function ReauthDialog({ onDone }: { onDone: (ok: boolean) => void }) {
  const session = useApi<Schemas['SessionInfo']>('/api/auth/session')
  const needsCode = session.data?.totp_enabled === true
  const [password, setPassword] = useState('')
  const [code, setCode] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const ref = useModal()

  async function submit(e: FormEvent) {
    e.preventDefault()
    setBusy(true)
    setError(null)
    const sentPassword = password
    const sentCode = code
    setPassword('') // never held longer than the submit
    setCode('')
    try {
      await post('/api/auth/reauth', sentCode ? { password: sentPassword, code: sentCode } : { password: sentPassword }, 'inline')
      onDone(true)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Re-authentication failed')
      setBusy(false)
    }
  }

  const cancel = () => {
    setPassword('')
    setCode('')
    onDone(false)
  }

  return (
    <dialog ref={ref} aria-labelledby="reauth-title" onCancel={cancel}>
      <form onSubmit={submit}>
        <h2 id="reauth-title">Confirm your password</h2>
        <p>This action needs a recent sign-in.</p>
        <Field label="Password" id="reauth-password">
          <Input id="reauth-password" type="password" autoComplete="current-password" value={password}
            onChange={(e) => setPassword(e.target.value)} required />
        </Field>
        {needsCode && (
          <Field label="Code" id="reauth-code" help="The code from your authenticator app.">
            <Input id="reauth-code" value={code} onChange={(e) => setCode(e.target.value)} required
              inputMode="numeric" autoComplete="one-time-code" />
          </Field>
        )}
        {error && <p role="alert">{error}</p>}
        <div className="actions">
          <Button variant="ghost" onClick={cancel}>Cancel</Button>
          <Button type="submit" variant="primary" busy={busy}>Confirm</Button>
        </div>
      </form>
    </dialog>
  )
}
