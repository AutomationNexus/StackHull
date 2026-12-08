import { useEffect, useId, useRef, useState } from 'react'
import { Link } from 'react-router'
import { post, type Schemas } from '../../api/client'
import { useAction } from '../../api/useAction'
import { JobView } from '../../components/JobView'
import { Alert } from '../../components/ui/Alert'
import { Badge } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { Panel } from '../../components/ui/Panel'
import { useModal } from '../../components/useModal'
import { appPath, phaseTone, retryState, statusCounts, statusTone, statusWord, type MapSegmentation } from './model'

const LISTED = 10

function plural(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`
}

/** The confirm step: a native modal. Cancel and Escape close it and send nothing. */
function RetryDialog({ count, busy, onConfirm, onClose }: { count: number; busy: boolean; onConfirm: () => void; onClose: () => void }) {
  const ref = useModal()
  const title = useId()
  return (
    <dialog ref={ref} className="app-dialog" aria-labelledby={title} onCancel={onClose}>
      <h2 id={title}>Retry the network migration?</h2>
      <p>
        {`Runs the migration again for the ${plural(count, 'app', 'apps')} that did not move. `}
        Apps that move are redeployed one at a time and restart briefly.
      </p>
      <div className="actions">
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="primary" busy={busy} onClick={onConfirm}>Retry migration</Button>
      </div>
    </dialog>
  )
}

/** The migration's phase, the apps that did not move, and the one write this page can make: a confirmed retry
    (`POST /api/network/segment {retry: true}`). The card changes only when the next map read returns. */
export function SegmentationCard({ seg, onReload }: { seg: MapSegmentation; onReload: () => void }) {
  const [asking, setAsking] = useState(false)
  const [jobId, setJobId] = useState<number | null>(null)
  const action = useAction()
  const retryBox = useRef<HTMLDivElement>(null)
  const retry = retryState(seg)
  const left = seg.apps.filter((a) => a.status !== 'segmented')
  const busy = action.pending || jobId !== null

  // The dialog is unmounted, not closed, so the browser has no element to hand focus back to: do it here.
  const wasAsking = useRef(false)
  useEffect(() => {
    if (wasAsking.current && !asking) retryBox.current?.querySelector('button')?.focus()
    wasAsking.current = asking
  }, [asking])

  const confirm = () => {
    void action.run(async () => {
      try {
        const accepted = await post<Schemas['JobAccepted']>('/api/network/segment', { retry: true })
        setJobId(accepted.job_id)
      } finally {
        setAsking(false)
      }
    })
  }

  return (
    <Panel title="Network segmentation">
      <p className="netmap-phase">
        <span>Phase</span>
        <Badge tone={phaseTone(seg.phase)} dot>{seg.phase || 'unknown'}</Badge>
        <span className="muted">{statusCounts(seg.apps)}</span>
      </p>
      {left.length > 0 && (
        <ul className="netmap-seg" aria-label="Apps that did not move">
          {left.slice(0, LISTED).map((a) => (
            <li key={a.app_id}>
              <Link to={appPath(a.app_id)}>{a.app_id}</Link>
              <Badge tone={statusTone(a.status)} dot>{statusWord(a.status)}</Badge>
              <span className="muted">{plural(a.attempts, 'attempt', 'attempts')}</span>
              {a.last_error ? <span className="netmap-err">{a.last_error}</span> : null}
            </li>
          ))}
          {left.length > LISTED && <li className="muted">{`and ${left.length - LISTED} more`}</li>}
        </ul>
      )}
      {action.error && <Alert tone="warn">{action.error}</Alert>}
      <div className="netmap-retry" ref={retryBox}>
        {retry.show && (
          <Button variant="primary" disabled={!retry.enabled || busy} onClick={() => setAsking(true)}>Retry</Button>
        )}
        <p className="muted">{retry.reason}</p>
      </div>
      {jobId !== null && (
        <JobView key={jobId} jobId={jobId} onEnd={() => { setJobId(null); onReload() }} />
      )}
      {asking && <RetryDialog count={left.length} busy={action.pending} onConfirm={confirm} onClose={() => setAsking(false)} />}
    </Panel>
  )
}
