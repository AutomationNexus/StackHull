import { useId, useState } from 'react'
import { Button } from '../../../components/ui/Button'
import { Field, Input } from '../../../components/ui/Field'
import { put, type StepProps } from '../steps'

export function TokenStep({ shared, onDone }: StepProps) {
  const [token, setToken] = useState('')
  const id = useId()
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault()
        put(shared, { token: token.trim() })
        onDone()
      }}
    >
      <Field label="Setup token" id={id}>
        <Input type="password" autoComplete="off" value={token} onChange={(e) => setToken(e.target.value)} />
      </Field>
      <p className="muted">Run <code>hull setup --issue-token</code> on the host if the token is lost or expired.</p>
      <div className="actions setup-foot">
        <Button type="submit" variant="primary" disabled={!token.trim()}>Continue</Button>
      </div>
    </form>
  )
}
