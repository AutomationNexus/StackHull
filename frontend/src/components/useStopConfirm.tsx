import { useState, type ReactNode } from 'react'
import { ApiError, api, post, type Schemas } from '../api/client'
import { StopDialog, type LifecycleVerb } from './StopDialog'

/**
 * The one place that fetches `/dependents` and decides between a direct queue and the dialog: Stop always
 * confirms, Restart only when the API says other apps depend on it. Shared by the dashboard panel, the app's
 * Actions tab and the stale-VPN notice so the three cannot drift.
 */
export function useStopConfirm({ appId, name, onStarted, onError }: {
  appId: string
  name: string
  onStarted: (jobId: number, verb: LifecycleVerb) => void
  onError: (message: string | null) => void
}) {
  const [pending, setPending] = useState<{ verb: LifecycleVerb; dependents: Schemas['AppDependents'] } | null>(null)
  const [busy, setBusy] = useState(false)

  async function act(verb: LifecycleVerb) {
    if (busy) return
    setBusy(true)
    onError(null)
    try {
      const dependents = await api<Schemas['AppDependents']>(`/api/apps/${appId}/dependents`)
      if (verb === 'restart' && !dependents.confirm_required) {
        onStarted((await post<Schemas['JobAccepted']>(`/api/apps/${appId}/restart`)).job_id, verb)
      } else {
        setPending({ verb, dependents })
      }
    } catch (err) {
      onError(err instanceof ApiError ? err.message : 'Request failed')
    } finally {
      setBusy(false)
    }
  }

  const dialog: ReactNode = pending && (
    <StopDialog appId={appId} name={name} verb={pending.verb} dependents={pending.dependents}
      onClose={() => setPending(null)}
      onStarted={(jobId) => { setPending(null); onStarted(jobId, pending.verb) }} />
  )

  return { act, busy, dialog }
}
