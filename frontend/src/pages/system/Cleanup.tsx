/* System → Cleanup: Preview, then the three groups — will be removed (with sizes and a total),
   kept for rollback, not managed by StackHull — and Apply, which runs the existing job against that preview id. */
import { useState } from 'react'
import { post, type Schemas } from '../../api/client'
import { useAction } from '../../api/useAction'
import { JobView } from '../../components/JobView'
import { Alert } from '../../components/ui/Alert'
import { Button } from '../../components/ui/Button'
import { ConfirmDialog } from '../../components/ui/ConfirmDialog'
import { EmptyState } from '../../components/ui/EmptyState'
import { PageHeader } from '../../components/ui/PageHeader'
import { Panel } from '../../components/ui/Panel'
import { Table, type Column } from '../../components/ui/Table'
import { bytes, shortDigest } from './format'

type Preview = Schemas['CleanupPreview']

const REMOVED: Column<Schemas['CleanupCandidate']>[] = [
  { key: 'repo', label: 'Image', render: (c) => (c.tag ? `${c.repo}:${c.tag}` : c.repo) },
  { key: 'digest', label: 'Digest', render: (c) => <code>{shortDigest(c.digest)}</code> },
  { key: 'size', label: 'Size', num: true, render: (c) => bytes(c.size) },
  { key: 'reason', label: 'Reason' },
]

const KEPT: Column<Schemas['KeptRollback']>[] = [
  { key: 'app', label: 'App' },
  { key: 'count', label: 'Images', num: true, render: (k) => String(k.digests.length) },
  { key: 'digests', label: 'Digests', render: (k) => <span className="digests">{k.digests.map((d) => <code key={d}>{shortDigest(d)}</code>)}</span> },
]

/** Preview which images a cleanup removes, then run it as a job; only images are ever removed. */
export function Cleanup() {
  const { error, run } = useAction()
  const [preview, setPreview] = useState<Preview | null>(null)
  const [jobId, setJobId] = useState<number | null>(null)
  const [running, setRunning] = useState(false)
  const [asking, setAsking] = useState(false)

  const load = () =>
    run(async () => {
      setPreview(await post<Preview>('/api/system/cleanup/preview', {}))
    })
  // A failure (an expired preview, say) is thrown to the dialog, which stays open and shows it.
  const apply = async (previewId: string) => {
    setRunning(true)
    try {
      setJobId((await post<Schemas['JobAccepted']>('/api/system/cleanup/apply', { preview_id: previewId })).job_id)
      setAsking(false)
    } catch (e) {
      setRunning(false)
      throw e
    }
  }
  const images = (n: number) => `${String(n)} image${n === 1 ? '' : 's'}`
  const total = preview?.candidates.reduce((n, c) => n + c.size, 0) ?? 0
  return (
    <div className="stack system-ops">
      <PageHeader
        title="Cleanup"
        summary={
          'Removes unused Docker images only. Volumes, networks and containers are never touched, and an image an app needs ' +
          'to roll back is always kept.'
        }
        actions={<Button disabled={running} onClick={() => void load()}>Preview</Button>}
      />
      {error && <Alert tone="fail">{error}</Alert>}
      {!preview && jobId === null && !error && (
        <EmptyState title="No preview yet">Press Preview to see what would be removed. Nothing is removed before you confirm it.</EmptyState>
      )}
      {preview && (
        <>
          <Panel title="Will be removed" actions={preview.candidates.length > 0 ? <span className="muted">{`Total: ${bytes(total)}`}</span> : undefined}>
            {preview.candidates.length === 0 ? (
              <EmptyState title="All clean">Nothing to remove.</EmptyState>
            ) : (
              <>
                <Table columns={REMOVED} rows={preview.candidates} rowKey={(c) => `${c.repo}@${c.digest}`} />
                <div className="actions">
                  <Button variant="danger" disabled={running} onClick={() => setAsking(true)}>Apply</Button>
                </div>
              </>
            )}
          </Panel>
          <div className="split">
            <Panel title="Kept for rollback">
              <Table columns={KEPT} rows={preview.kept_rollback} rowKey={(k) => k.app} empty="No app has a rollback image yet." />
            </Panel>
            <Panel title="Not managed by StackHull">
              <p className="cleanup-count">{images(preview.left_alone)}</p>
              <p className="muted">Left alone: an image of a repository StackHull does not manage is never removed.</p>
            </Panel>
          </div>
        </>
      )}
      {asking && preview && (
        <ConfirmDialog title={`Remove ${images(preview.candidates.length)}?`} confirmLabel="Remove images"
          onConfirm={() => apply(preview.preview_id)} onCancel={() => setAsking(false)}>
          {`This frees about ${bytes(total)}. An image that is needed again later is downloaded again.`}
        </ConfirmDialog>
      )}
      {jobId !== null && <JobView key={jobId} jobId={jobId} onEnd={() => { setRunning(false); setPreview(null) }} />}
    </div>
  )
}
