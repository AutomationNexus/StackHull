import { useState } from 'react'
import { post, type Schemas } from '../../api/client'
import { useAction } from '../../api/useAction'
import { useApi } from '../../api/useApi'
import { JobView } from '../JobView'
import { Badge, type Tone } from '../ui/Badge'
import { Button } from '../ui/Button'
import { Panel } from '../ui/Panel'

type Edge = Schemas['EdgeStatus']

const WORDS: Record<Edge['state'], [tone: Tone, text: string]> = {
  not_needed: ['info', 'Not needed'], absent: ['warn', 'Not installed'], stopped: ['warn', 'Stopped'],
  running: ['ok', 'Running'], unhealthy: ['fail', 'Not answering'],
}

/** What stands behind the edge, or that nothing waits for it. */
function served(e: Edge): string {
  const apps = e.routed_apps.length, routes = e.external_routes
  const parts = [apps > 0 && `${apps} ${apps === 1 ? 'app' : 'apps'}`, routes > 0 && `${routes} external ${routes === 1 ? 'route' : 'routes'}`].filter(Boolean)
  if (parts.length === 0) return 'Nothing uses it yet. It is installed with the first app on your domain.'
  return `${parts.join(' and ')} ${apps + routes === 1 ? 'is' : 'are'} reached through it${e.state === 'running' ? '.' : ', and cannot be reached now.'}`
}

/** The edge (Traefik): where it stands, and the repair that messages elsewhere in the panel send people here for. */
export function EdgeState() {
  const edge = useApi<Edge>('/api/edge/status', { focusRefresh: true })
  const [job, setJob] = useState<{ id: number; ended: boolean } | null>(null)
  const { error, pending, run } = useAction()
  const e = edge.data
  const busy = pending || (job !== null && !job.ended)
  const repair = () => run(async () => setJob({ id: (await post<Schemas['JobAccepted']>('/api/edge/repair')).job_id, ended: false }))
  return (
    <Panel title="Edge (Traefik)" id="edge-state" loading={!e && !edge.error}
      description="Traefik takes the requests for your domain and passes them to the panel and the apps."
      actions={e?.domain ? <Button busy={busy} onClick={() => void repair()}>Repair edge</Button> : undefined}>
      {edge.error && <p role="alert">{`The state of the edge could not be read: ${edge.error}`}</p>}
      {e && !e.domain && <p className="muted">Set and save a domain first. Without one there is no edge.</p>}
      {e?.domain && (
        <>
          <p><Badge tone={WORDS[e.state][0]} dot>{WORDS[e.state][1]}</Badge>{e.reason && ` ${e.reason}`}</p>
          <p>{served(e)}</p>
          {e.ports_blocked && <p role="note">{`Another program holds port ${e.http_port} or ${e.https_port}. Stop it first; a repair cannot take the port from it.`}</p>}
          <p className="muted">A repair writes the edge files again, then installs, starts or restarts Traefik. The panel and the apps on your domain can be away for a moment.</p>
        </>
      )}
      {error && <p role="alert">{error}</p>}
      {job && <JobView key={job.id} jobId={job.id} onEnd={() => { setJob({ id: job.id, ended: true }); edge.reload() }} />}
    </Panel>
  )
}
