import { useState } from 'react'
import { post, type Schemas } from '../../api/client'
import { useApi } from '../../api/useApi'
import { Button } from '../../components/ui/Button'
import { ConfirmDialog } from '../../components/ui/ConfirmDialog'
import { Panel } from '../../components/ui/Panel'
import { when } from '../../lib/time'

/**
 * Undo the takeover of an external route: the app goes, the old route comes back. Nothing shows for an app that took
 * no route over. The server says beforehand if an undo is refused; that can pass (a job that runs), so the page
 * mounts this again when a job ends, and it reads again when the window gets the focus back.
 */
export function TakeoverUndo({ app, busy, onJob }: { app: Schemas['AppDetail']; busy: boolean; onJob: (jobId: number) => void }) {
  const state = useApi<Schemas['TakeoverState']>(`/api/apps/${app.id}/takeover`, { focusRefresh: true })
  const [asking, setAsking] = useState(false)
  const t = state.data
  if (state.error && state.status !== 404) return <p role="alert">{`The state of the route takeover could not be read: ${state.error}`}</p>
  if (!t?.host) return null
  const undo = async () => {
    const { job_id } = await post<Schemas['JobAccepted']>(`/api/apps/${app.id}/takeover/undo`)
    setAsking(false)
    onJob(job_id)
  }
  return (
    <Panel title="Undo the route takeover" id="takeover-undo"
      description={<>{app.name} took over the external route <code>{t.host}</code>{t.taken_at && ` on ${when(t.taken_at)}`}.</>}>
      <p>{t.undo_until ? `You can undo this until ${when(t.undo_until)}.` : 'There is no deadline: the old route is kept until it is put back.'}</p>
      {!t.available && <p id="takeover-refused" role="note">{`Not possible now: ${t.refused_reason ?? 'the server gave no reason'}`}</p>}
      <div className="actions row">
        <Button variant="danger" disabled={busy || !t.available} aria-describedby={t.available ? undefined : 'takeover-refused'}
          onClick={() => setAsking(true)}>Undo takeover</Button>
      </div>
      {asking && (
        <ConfirmDialog title="Undo the route takeover?" confirmLabel={app.installed ? `Remove ${app.name} and restore the route` : 'Restore the route'}
          onConfirm={undo} onCancel={() => setAsking(false)}>
          {app.installed && <p><strong>{`This removes ${app.name}.`}</strong> Its config and data are kept.</p>}
          <p>The old route for <code>{t.host}</code> is put back, and the address goes to the old service again.</p>
          {t.public && <p><strong>The old route has no StackHull login.</strong> Anyone who can reach the address can open the old service again. StackHull may ask for your password first.</p>}
        </ConfirmDialog>
      )}
    </Panel>
  )
}
