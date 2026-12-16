import { useState } from 'react'
import { describeError, post, type Schemas } from '../api/client'
import { edgeStuck, type Edge } from './edge'
import { JobView } from './JobView'
import { Badge } from './ui/Badge'
import { Button } from './ui/Button'
import { KeyValue } from './ui/KeyValue'

interface Props {
  edge: Edge
  /** What the install is of: "this app" or "this stack". */
  what: 'app' | 'stack'
  /** The id of the state text: the install button's description when the edge is not running. */
  reasonId?: string
  /** The repair job ended (any way): the caller reads the preview again. */
  onRepaired: () => void
  /** The way out that leaves the edge alone; left out where the dialog has no exposure to change. */
  onLan?: () => void
}

/** "Edge (Traefik)": Running, Will be installed and started with this app, or Not running: <reason>. A broken edge
    offers Repair edge (queues `edge.apply`, shown here as a job) and, where the dialog can, Install on LAN instead. */
export function EdgeLine({ edge, what, reasonId, onRepaired, onLan }: Props) {
  const [job, setJob] = useState<number | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const stuck = edgeStuck(edge)

  async function repair() {
    setBusy(true)
    setError(null)
    try {
      const r = await post<Schemas['JobAccepted']>('/api/edge/repair')
      setJob(r.job_id)
    } catch (err) {
      setError(describeError(err))
      setBusy(false)
    }
  }

  function ended() {
    setBusy(false)
    onRepaired()
  }

  const state = stuck
    ? <span id={reasonId} role="status" data-tone="warn">{edge.reason ? `Not running: ${edge.reason}` : 'Not running'}</span>
    : edge.state === 'running'
      ? <span id={reasonId} aria-live="polite"><Badge tone="ok" dot>Running</Badge></span>
      : <span id={reasonId} role="status" data-tone="info">{`Will be installed and started with this ${what}`}</span>

  return (
    <div className="edge-line">
      <KeyValue label="Edge" items={[{ term: 'Edge (Traefik)', value: state }]} />
      {stuck && (
        <div className="edge-actions">
          <Button size="sm" busy={busy} onClick={() => void repair()}>Repair edge</Button>
          {onLan && <Button size="sm" disabled={busy} onClick={onLan}>Install on LAN instead</Button>}
        </div>
      )}
      {error && <p role="alert">{error}</p>}
      {job !== null && <JobView jobId={job} onEnd={ended} />}
    </div>
  )
}
