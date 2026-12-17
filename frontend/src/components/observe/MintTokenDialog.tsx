import { useState } from 'react'
import { post, type Schemas } from '../../api/client'
import { useAction } from '../../api/useAction'
import { Alert } from '../ui/Alert'
import { Button } from '../ui/Button'
import { useModal } from '../useModal'

/**
 * Mints one push token for an agent and shows it once. The password is confirmed by the API client's shared
 * re-auth path (the same one Reveal uses): the mint answers `reauth_required` when the sign-in is not recent, the
 * client opens the password dialog and retries. The token comes back in this one answer and is held in this
 * component's state only: never stored, logged or refetched, and dropped when the dialog closes (its unmount).
 * `onMinted` carries no value; it only tells the page to reload its token counts.
 */
export function MintTokenDialog({ agent, onClose, onMinted }: {
  agent: { id: string; name: string }
  onClose: () => void
  onMinted: () => void
}) {
  const ref = useModal()
  const [value, setValue] = useState<string | null>(null)
  const [copy, setCopy] = useState<'idle' | 'copied' | 'failed'>('idle')
  const { error, pending, run } = useAction()

  const mint = () =>
    run(async () => {
      const minted = await post<Schemas['MintedAgentToken']>(`/api/observe/agents/${encodeURIComponent(agent.id)}/tokens`)
      setValue(minted.value)
      setCopy('idle')
      onMinted()
    })

  const close = () => {
    setValue(null)
    onClose()
  }

  const copyValue = async () => {
    if (value === null) return
    try {
      await navigator.clipboard.writeText(value)
      setCopy('copied')
    } catch {
      setCopy('failed') // the field is selectable; copying is a convenience, not the only way
    }
  }

  return (
    <dialog ref={ref} aria-labelledby="mint-title" onCancel={close}>
      <h2 id="mint-title">{`Mint a push token for ${agent.name}`}</h2>
      {value === null ? (
        <>
          <p>
            The token lets this agent push its metrics and logs to this hub. You will confirm your password if your
            sign-in is not recent, then the token is shown once.
          </p>
          {error && <p role="alert">{error}</p>}
          <div className="actions">
            <Button variant="ghost" onClick={close}>Cancel</Button>
            <Button variant="primary" busy={pending} onClick={() => void mint()}>Mint token</Button>
          </div>
        </>
      ) : (
        <>
          <Alert tone="warn">
            This token is shown once. Copy it now and store it on the agent: it cannot be shown again, and closing
            this window forgets it. Mint another and revoke this one if it is lost.
          </Alert>
          <input className="observe-token-value" readOnly value={value} aria-label="New push token"
            spellCheck={false} autoComplete="off" onFocus={(e) => e.currentTarget.select()} />
          <div className="actions row">
            <Button onClick={() => void copyValue()}>Copy</Button>
            {copy === 'copied' && <span role="status">Copied.</span>}
            {copy === 'failed' && <span role="status">Could not copy; select the token and copy it by hand.</span>}
          </div>
          <div className="actions">
            <Button variant="primary" onClick={close}>Done</Button>
          </div>
        </>
      )}
    </dialog>
  )
}
