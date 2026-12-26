import { useState } from 'react'
import { Link } from 'react-router'
import { api } from '../../api/client'
import { useAction } from '../../api/useAction'
import { useApi } from '../../api/useApi'
import { Badge } from '../ui/Badge'
import { Button } from '../ui/Button'
import { ConfirmDialog } from '../ui/ConfirmDialog'
import { Panel } from '../ui/Panel'
import { Segmented } from '../ui/Toolbar'
import type { DnsStatus, Mode } from './types'

const MODES: readonly (readonly [Mode, string])[] = [['off', 'Off'], ['review', 'Review'], ['auto', 'Auto']]

/** The token check reads Cloudflare, so it is mounted only while DNS is not off. */
function TokenCheck() {
  const token = useApi<{ valid: boolean; zone_found: boolean }>('/api/dns/token/verify')
  if (!token.data) return null
  return (
    <>
      <Badge tone={token.data.valid ? 'ok' : 'fail'} dot>{token.data.valid ? 'valid' : 'not valid'}</Badge>{' '}
      <Badge tone={token.data.zone_found ? 'ok' : 'fail'} dot>{token.data.zone_found ? 'zone found' : 'zone not found'}</Badge>{' '}
    </>
  )
}

/** Mode, last run, Run now and the token state; the token itself is set on Certificates. */
export function DnsHeader({ status, onChanged }: { status: DnsStatus; onChanged: () => void }) {
  const [asking, setAsking] = useState(false)
  const [releasing, setReleasing] = useState(false)
  const { error, run } = useAction()
  const setMode = async (mode: Mode) => {
    await api('/api/settings/dns', { method: 'PUT', body: { mode } })
    setAsking(false)
    onChanged()
  }
  const pick = (m: Mode) => (m === 'auto' && status.mode !== 'auto' ? setAsking(true) : void run(() => setMode(m)))
  const release = async () => {
    await api('/api/dns/release', { method: 'POST' })
    setReleasing(false)
    onChanged()
  }
  const last = status.last_run
  const runNow = () => run(async () => { await api('/api/dns/run', { method: 'POST' }); onChanged() })
  return (
    <Panel title="Mode and run" actions={
      <Button variant="primary" disabled={status.mode === 'off'} onClick={() => void runNow()}>Run now</Button>}>
      <div className="stack">
        {status.hold && (
          <div role="alert" className="banner" data-tone="warn">
            <p><strong>DNS is on hold.</strong> {`Why: ${status.hold}. No record is written without your review until you release it.`}</p>
            <Button onClick={() => setReleasing(true)}>Release the hold</Button>
          </div>
        )}
        <Segmented label="DNS mode" value={status.mode as Mode} options={MODES} onChange={pick} />
        {status.mode === 'off' && <p className="muted">DNS is off: StackHull makes no Cloudflare call. Switch to Review to check the token, preview a plan or import the zone.</p>}
        <p>
          Last run:{' '}
          {last ? <><Badge tone={last.status === 'ok' ? 'ok' : 'warn'} dot>{last.status}</Badge> {last.at ?? ''} {last.reason}</> : 'never'}
        </p>
        <p>
          Token:{' '}
          {status.cloudflare_configured ? <Badge tone="ok" dot>stored</Badge> : <Badge tone="warn" dot>not stored</Badge>}{' '}
          {status.cloudflare_configured && status.mode !== 'off' && <TokenCheck />}
          <Link to="/settings/certificates#cloudflare-token">Set the Cloudflare token in Certificates</Link>
        </p>
        {!status.domain_set && <p role="note">No domain is set yet. DNS needs one first.</p>}
        {error && <p role="alert">{error}</p>}
      </div>
      {asking && (
        <ConfirmDialog title="Switch to auto?" confirmLabel="Switch to auto" tone="primary" onConfirm={() => setMode('auto')} onCancel={() => setAsking(false)}>
          StackHull creates and updates its own records automatically; deletes and changes to records it does not own still wait for you.
        </ConfirmDialog>
      )}
      {releasing && (
        <ConfirmDialog title="Let this machine manage the zone?" confirmLabel="Release the hold" onConfirm={release} onCancel={() => setReleasing(false)}>
          Only one install may manage a zone. Release the hold only when no other StackHull manages it any more: in auto mode the next run
          points the StackHull records at this machine. You confirm your password first.
        </ConfirmDialog>
      )}
    </Panel>
  )
}
