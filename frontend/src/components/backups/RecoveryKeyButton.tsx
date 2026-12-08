import { useState } from 'react'
import { post, type Schemas } from '../../api/client'
import { useAction } from '../../api/useAction'
import { Button } from '../ui/Button'
import { RecoveryKeyDialog } from './RecoveryKeyDialog'

/**
 * "Show recovery key": one re-auth'd POST (the client opens the ReauthDialog on `reauth_required`
 * and retries once), then the dialog. The text lives only in this component's state for as long as
 * the dialog is open — it is not fetched on mount, on focus or on any refetch, never logged, and
 * never written to storage or a query cache.
 */
export function RecoveryKeyButton({ disabled = false, onSaved }: { disabled?: boolean; onSaved?: () => void }) {
  const [key, setKey] = useState<string | null>(null)
  const { error, run } = useAction()
  const reveal = () =>
    run(async () => {
      const r = await post<Schemas['RecoveryKeyOut']>('/api/backups/encryption/recovery-key')
      setKey(r.recovery_key)
    })
  return (
    <>
      <Button disabled={disabled} onClick={() => void reveal()}>Show recovery key</Button>
      {error && <p role="alert">{error}</p>}
      {key !== null && <RecoveryKeyDialog recoveryKey={key} onClose={() => { setKey(null); onSaved?.() }} />}
    </>
  )
}
