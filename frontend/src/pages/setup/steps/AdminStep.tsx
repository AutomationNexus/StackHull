import { useId, useState } from 'react'
import { ApiError, post } from '../../../api/client'
import { useAuth } from '../../../auth/context'
import { Button } from '../../../components/ui/Button'
import { Field, Input } from '../../../components/ui/Field'
import { put, type StepProps } from '../steps'

const MIN = 12

export function AdminStep({ shared, onDone, onBack }: StepProps) {
  const { refresh } = useAuth()
  const [username, setUsername] = useState('admin')
  const [password, setPassword] = useState('')
  const [confirm, setConfirm] = useState('')
  const [error, setError] = useState<string | null>(null)
  const id = useId()
  const problem =
    password.length < MIN ? `Password must be at least ${MIN} characters.`
    : password !== confirm ? 'Passwords do not match.'
    : password === username ? 'Password must differ from the username.' : null

  async function submit() {
    const body = { token: shared.token, username, password }
    put(shared, { token: '' }) // held for this one POST only, whatever it answers
    setPassword('')
    setConfirm('')
    try {
      await post('/api/auth/setup', body, 'public')
      await refresh()
      onDone()
    } catch (e) {
      setError(
        e instanceof ApiError && e.code === 'invalid_setup_token'
          ? 'Token is wrong, used or expired'
          : e instanceof ApiError ? e.message : 'Request failed',
      )
    }
  }

  return (
    <form onSubmit={(e) => { e.preventDefault(); void submit() }}>
      <Field label="Username" id={`${id}-user`}>
        <Input value={username} onChange={(e) => setUsername(e.target.value)} />
      </Field>
      {/* the rule that still fails is the password's help text, read with it, not an alert per keystroke */}
      <Field label="Password" id={`${id}-pw`} help={(password && problem) || undefined}>
        <Input type="password" autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} />
      </Field>
      <Field label="Confirm password" id={`${id}-confirm`}>
        <Input type="password" autoComplete="new-password" value={confirm} onChange={(e) => setConfirm(e.target.value)} />
      </Field>
      {error && <p role="alert">{error}</p>}
      <div className="actions setup-foot">
        <Button onClick={onBack}>Back</Button>
        <Button type="submit" variant="primary" disabled={!username || problem !== null}>Create administrator</Button>
      </div>
    </form>
  )
}
