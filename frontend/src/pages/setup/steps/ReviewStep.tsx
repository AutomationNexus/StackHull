import { useEffect, useState } from 'react'
import { ApiError, post, type Schemas } from '../../../api/client'
import { RecoveryKeyCard } from '../../../components/backups/RecoveryKeyCard'
import { Button } from '../../../components/ui/Button'
import { put, type StepProps } from '../steps'

export function ReviewStep({ shared, summaries, onDone, onBack }: StepProps) {
  const [order, setOrder] = useState<string[] | null>(shared.apps.length ? null : [])
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (order !== null) return
    Promise.all(shared.apps.map((id) => post<Schemas['InstallPreview']>(`/api/apps/${id}/install/preview`)))
      .then((previews) => setOrder([...new Set(previews.flatMap((p) => p.order))]))
      .catch((e) => setError(e instanceof ApiError ? e.message : 'Request failed'))
  }, [order, shared.apps])

  return (
    <section aria-label="Review" className="setup-review">
      <div className="summary">{summaries}</div>
      <RecoveryKeyCard />
      {error && <p role="alert">{error}</p>}
      {order && (order.length ? (<>
        <p className="muted">Install order</p>
        <ol className="order" aria-label="Install order">{order.map((id) => <li key={id}>{id}</li>)}</ol>
      </>) : <p className="muted">No apps selected; install them later from the store.</p>)}
      {order === null && !error && <p className="loading">Loading...</p>}
      <div className="actions setup-foot">
        <Button onClick={onBack}>Back</Button>
        <Button variant="primary" disabled={order === null} onClick={() => { put(shared, { order: order ?? [] }); onDone() }}>
          Install
        </Button>
      </div>
    </section>
  )
}
