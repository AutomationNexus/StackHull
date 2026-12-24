/* The action behind an "App updates available" row (Phase 5, action center): it previews exactly what "Apply all
   safe" would take (GET /api/updates/plan — the same list the Updates page and `stackhull update --all --safe`
   show) and then queues it. A plan that is empty says so instead of offering a button. */
import { useEffect, useState } from 'react'
import { Link } from 'react-router'
import { api, describeError, post, type Schemas } from '../../api/client'
import { useAction } from '../../api/useAction'
import { Alert } from '../../components/ui/Alert'
import { Button } from '../../components/ui/Button'
import { modalProps, useModal } from '../../components/useModal'

type Plan = Schemas['SafePlanOut']
type Gated = Schemas['GatedOffer']

const GATED: Record<Gated['reason'], string> = {
  major: 'a major release',
  untested: 'above the tested ceiling',
  unverified: 'unverified',
  held: 'held',
}

/** `sonarr main 4.0.1 → 4.0.2 (patch)`. */
const entryText = (e: Plan['entries'][number]) =>
  `${e.app} ${e.container} ${e.current} → ${e.target}${e.bump ? ` (${e.bump})` : ''}`

/** A dialog that reads the safe plan, shows it, and applies it; queued job ids become links. */
export function SafeApplyDialog({ onClose, onQueued }: { onClose: () => void; onQueued: () => void }) {
  const ref = useModal()
  const [plan, setPlan] = useState<Plan | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [queued, setQueued] = useState<number[] | null>(null)
  const { error, pending, run } = useAction()

  useEffect(() => {
    let live = true
    api<Plan>('/api/updates/plan')
      .then((p) => live && setPlan(p))
      .catch((e: unknown) => live && setLoadError(describeError(e)))
    return () => {
      live = false
    }
  }, [])

  const apply = () =>
    void run(async () => {
      const out = await post<Schemas['ApplyAccepted']>('/api/updates/apply', { all: true, safe: true })
      setQueued(out.job_ids)
      onQueued()
    })

  const ready = plan?.entries.length ?? 0
  return (
    <dialog ref={ref} className="app-dialog safe-apply" aria-label="Apply safe updates" {...modalProps(pending, onClose)}>
      <h2>Apply safe updates</h2>
      {loadError && <Alert tone="fail">{loadError}</Alert>}
      {!plan && !loadError && <p role="status">Reading what is safe to apply…</p>}
      {plan && queued === null && (
        ready === 0
          ? <p className="muted">Nothing is safe to apply right now.</p>
          : (
            <>
              <ul className="nu-list" aria-label="Safe updates">
                {plan.entries.map((e) => (
                  <li className="nu-row" key={`${e.app}/${e.container}`}><p>{entryText(e)}</p></li>
                ))}
              </ul>
              <p>{`${ready} safe update${ready === 1 ? '' : 's'} ready: patch, minor and tracked releases at or below the
                tested ceiling. Each one snapshots its config and is health-gated before it is kept.`}</p>
            </>
          )
      )}
      {plan && plan.gated.length > 0 && (
        <p className="muted">{`Left for a manual apply: ${plan.gated.map((g) => `${g.app} ${g.tag} (${GATED[g.reason] ?? g.reason})`).join('; ')}.`}</p>
      )}
      {queued !== null && (
        <div role="status">
          <p>{`Queued ${queued.length} update job${queued.length === 1 ? '' : 's'}.`}</p>
          <ul className="nu-list" aria-label="Queued jobs">
            {queued.map((id) => (
              <li className="nu-row" key={id}><Link to={`/jobs/${String(id)}`}>{`Job ${String(id)}`}</Link></li>
            ))}
          </ul>
        </div>
      )}
      {error && <Alert tone="fail">{error}</Alert>}
      <div className="actions">
        {queued === null && ready > 0 && (
          <Button variant="primary" busy={pending} onClick={apply}>{`Apply ${ready} safe update${ready === 1 ? '' : 's'}`}</Button>
        )}
        <Button onClick={onClose} disabled={pending}>{queued === null ? 'Cancel' : 'Done'}</Button>
      </div>
    </dialog>
  )
}
