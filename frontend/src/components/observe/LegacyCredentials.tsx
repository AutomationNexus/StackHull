import { useState } from 'react'
import { post, type Schemas } from '../../api/client'
import { useApi } from '../../api/useApi'
import { Button } from '../ui/Button'
import { ConfirmDialog } from '../ui/ConfirmDialog'
import { Panel } from '../ui/Panel'

const PURGE_MAX = 200 // what one request may name (api/routers/observe.py: LEGACY_MAX)

/**
 * The observe and federation credentials the 2.0 upgrade kept for a rollback to 1.x: names only, never a value. The
 * panel is there only while some are left. Deleting them asks for the password and cannot be undone.
 */
export function LegacyCredentials() {
  const kept = useApi<Schemas['LegacyCredentials']>('/api/observe/legacy')
  const [asking, setAsking] = useState(false)
  const [note, setNote] = useState<string | null>(null)
  const names = kept.data?.names ?? []

  const purge = async () => {
    const r = await post<Schemas['LegacyPurged']>('/api/observe/legacy/purge', { names: names.slice(0, PURGE_MAX) })
    setAsking(false)
    setNote(`Deleted ${r.removed.length} old ${r.removed.length === 1 ? 'credential' : 'credentials'}.`)
    kept.reload()
  }

  if (names.length === 0 && !kept.error && !note) return null
  return (
    <Panel title="Old 1.x credentials" id="observe-legacy"
      description="The upgrade to 2.0 kept these so you could go back to 1.x. Version 2 never reads them.">
      {kept.error && <p role="alert">{kept.error}</p>}
      <p role="status">{note}</p>
      {names.length > 0 && (
        <>
          <ul className="observe-legacy" aria-label="Old 1.x credentials">
            {names.map((n) => <li key={n}><code>{n}</code></li>)}
          </ul>
          <div className="actions row">
            <Button variant="danger" onClick={() => setAsking(true)}>Delete old credentials</Button>
          </div>
        </>
      )}
      {asking && (
        <ConfirmDialog title="Delete the old 1.x credentials?" confirmLabel="Delete them" cancelLabel="Keep" tone="danger"
          onConfirm={purge} onCancel={() => setAsking(false)}>
          This cannot be undone. If you go back to 1.x afterwards, it has none of them.
        </ConfirmDialog>
      )}
    </Panel>
  )
}
