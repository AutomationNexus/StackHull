import { useState } from 'react'
import { post, type Schemas } from '../../api/client'
import { useAction } from '../../api/useAction'
import { useApi } from '../../api/useApi'
import { FormDialog } from '../settings/FormDialog'
import { Toggle } from '../ui/Field'

/** Back up some installed apps now: `POST /api/backups/run` with the ticked apps, and whether retention leaves the set alone. */
export function ChosenAppsDialog({ onStarted, onCancel }: { onStarted: (jobId: number) => void; onCancel: () => void }) {
  const apps = useApi<Schemas['AppList']>('/api/apps')
  const [chosen, setChosen] = useState<string[]>([])
  const [pinned, setPinned] = useState(false)
  const { error, pending, run } = useAction()
  const installed = (apps.data?.apps ?? []).filter((a) => a.installed)
  const toggle = (id: string) => setChosen((cur) => (cur.includes(id) ? cur.filter((x) => x !== id) : [...cur, id]))
  const submit = () => run(async () => {
    const r = await post<Schemas['JobAccepted']>('/api/backups/run', { apps: chosen, pinned })
    onStarted(r.job_id)
  })
  return (
    <FormDialog title="Back up chosen apps" submitLabel="Back up" submitDisabled={chosen.length === 0} busy={pending}
      error={error ?? apps.error}
      description="Makes one set with only these apps. StackHull's own database is not in it; Run now takes everything."
      onSubmit={() => void submit()} onCancel={onCancel}>
      <fieldset className="nu-events">
        <legend>Apps</legend>
        {installed.map((a) => (
          <label key={a.id}><input type="checkbox" checked={chosen.includes(a.id)} onChange={() => toggle(a.id)} /> {a.id}</label>
        ))}
        {apps.data && installed.length === 0 && <span className="muted">No app is installed yet.</span>}
      </fieldset>
      <Toggle label="Pin this set, so retention never deletes it" checked={pinned} onChange={(e) => setPinned(e.target.checked)} />
    </FormDialog>
  )
}
