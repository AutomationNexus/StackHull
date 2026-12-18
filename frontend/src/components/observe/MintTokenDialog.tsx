import { useEffect, useRef, useState, type SyntheticEvent } from 'react'
import { ApiError, post, type Schemas } from '../../api/client'
import { useAction } from '../../api/useAction'
import { Alert } from '../ui/Alert'
import { Button } from '../ui/Button'
import { useModal } from '../useModal'
import { clearMintCutOff, markMintCutOff } from './mintGuard'

/**
 * Mints one push token for an agent and shows it once. The password is confirmed by the API client's shared
 * re-auth path (the same one Reveal uses): the mint answers `reauth_required` when the sign-in is not recent, the
 * client opens the password dialog and retries. The token comes back in this one answer and is held in this
 * component's state only: never stored, logged or refetched, and dropped when the dialog closes (its unmount).
 * `onMinted` carries no value; it only tells the page to reload its token counts.
 *
 * The dialog cannot be closed (Cancel, Escape) while the request is in flight: the token is created on the server
 * when the request is served, and a dialog that closed first would drop the only copy of it. A hub that cannot
 * mint yet answers 409; that is shown as a plain notice with the server's words, never as a failure.
 *
 * Leaving the page while a mint is in flight, or before a shown token is copied, loses the only copy. A tab close
 * or reload asks first (`beforeunload`); a route change cannot be stopped here, so the agent's id (never the token)
 * is remembered in `mintGuard` and the Observe page offers to mint again when the user returns.
 */
export function MintTokenDialog({ agent, onClose, onMinted }: {
  agent: { id: string; name: string }
  onClose: () => void
  onMinted: () => void
}) {
  const ref = useModal()
  const [value, setValue] = useState<string | null>(null)
  const [copy, setCopy] = useState<'idle' | 'copied' | 'failed'>('idle')
  const [refused, setRefused] = useState<string | null>(null)
  const { error, pending, run } = useAction()
  const closed = useRef(false)
  const mounted = useRef(true)
  const atRisk = pending || (value !== null && copy !== 'copied')
  const risk = useRef(atRisk)
  useEffect(() => { risk.current = atRisk })

  // Closing the tab or reloading with the only copy of a token on screen (or in flight) asks first.
  useEffect(() => {
    if (!atRisk) return
    const warn = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = '' }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [atRisk])

  // Unmounted by anything but this dialog's own close (a route change): the token, if made, is lost.
  useEffect(() => () => { if (risk.current && !closed.current) markMintCutOff(agent.id) }, [agent.id])

  // Whether the dialog is still on screen when the request answers. A request that outlives the dialog has nowhere
  // to show its token, so its answer must change nothing: least of all the record of the cut-off made at unmount.
  useEffect(() => {
    mounted.current = true
    return () => { mounted.current = false }
  }, [])

  const mint = () =>
    run(async () => {
      setRefused(null)
      try {
        const minted = await post<Schemas['MintedAgentToken']>(`/api/observe/agents/${encodeURIComponent(agent.id)}/tokens`)
        if (!mounted.current) return // left mid-mint: the token is lost, and the cut-off stays on record for the page
        setValue(minted.value)
        setCopy('idle')
        clearMintCutOff(agent.id) // this mint, shown to the user, stands in for the one that was cut off
        onMinted()
      } catch (e) {
        // A conflict is the hub declining for now (no receiver in this build yet, or the agent's tokens are all in
        // use): it says why and nothing was created. Anything else is a failure and is reported as one.
        if (e instanceof ApiError && e.status === 409) setRefused(e.message)
        else throw e
      }
    })

  const close = () => {
    if (pending) return // the answer may carry the only copy of a token: wait for it
    closed.current = true // the user closed it: not a cut-off
    setValue(null)
    onClose()
  }

  // A browser may close a modal dialog on a second Escape even though the first was refused: open it again.
  const keepOpen = (e: SyntheticEvent<HTMLDialogElement>) => {
    const d = e.currentTarget
    if (!pending || d.open) return
    if (typeof d.showModal === 'function') d.showModal()
    else d.setAttribute('open', '')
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
    <dialog ref={ref} aria-labelledby="mint-title"
      onCancel={(e) => { if (pending) e.preventDefault(); else close() }} onClose={keepOpen}>
      <h2 id="mint-title">{`Mint a push token for ${agent.name}`}</h2>
      {value === null ? (
        <>
          <p>
            The token lets this agent push its metrics and logs to this hub. You will confirm your password if your
            sign-in is not recent, then the token is shown once.
          </p>
          {refused && <Alert tone="warn">{refused}</Alert>}
          {error && <p role="alert">{error}</p>}
          <p role="status">{pending ? 'Minting the token. Keep this window open until it is shown.' : ''}</p>
          <div className="actions">
            <Button variant="ghost" disabled={pending} onClick={close}>Cancel</Button>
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
            <span role="status">
              {copy === 'copied' ? 'Copied.' : copy === 'failed' ? 'Could not copy; select the token and copy it by hand.' : ''}
            </span>
          </div>
          <div className="actions">
            <Button variant="primary" onClick={close}>Done</Button>
          </div>
        </>
      )}
    </dialog>
  )
}
