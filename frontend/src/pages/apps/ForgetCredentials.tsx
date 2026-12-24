import { useState } from 'react'
import { post, type Schemas } from '../../api/client'
import { useApi } from '../../api/useApi'
import { Button } from '../../components/ui/Button'
import { ConfirmDialog } from '../../components/ui/ConfirmDialog'
import { Panel } from '../../components/ui/Panel'

const FORGET_MAX = 200 // what one request may name (api/routers/credentials.py: FORGET_MAX)
const count = (n: number) => `${n} stored ${n === 1 ? 'credential' : 'credentials'}`

/**
 * The credentials StackHull still keeps for an app that is not installed: names only, never a value. Only the names
 * on the screen are sent, so nothing that was stored meanwhile goes with them. The server asks for the password.
 */
export function ForgetCredentials({ app }: { app: Schemas['AppDetail'] }) {
  const path = `/api/apps/${app.id}/credentials/forget`
  const kept = useApi<Schemas['ForgettableOut']>(path)
  const [asking, setAsking] = useState(false)
  const [note, setNote] = useState<string | null>(null)
  const names = (kept.data?.names ?? []).slice(0, FORGET_MAX)

  const forget = async () => {
    const r = await post<Schemas['ForgottenOut']>(path, { names })
    setAsking(false)
    setNote(`Deleted ${count(r.removed.length)}.${r.skipped > 0 ? ` ${r.skipped} no longer existed.` : ''}`)
    kept.reload()
  }

  if (names.length === 0 && !kept.error && !note) return null
  return (
    <Panel title="Kept credentials" id="forget-credentials"
      description={`StackHull keeps the logins of ${app.name} after it is removed, so a reinstall can use them again.`}>
      {kept.error && (kept.status === 409
        ? <p role="note">{`They cannot be deleted now: ${kept.error}`}</p>
        : <p role="alert">{kept.error}</p>)}
      <p role="status">{note}</p>
      {names.length > 0 && !kept.error && (
        <>
          <ul aria-label="Kept credentials">{names.map((n) => <li key={n}><code>{n}</code></li>)}</ul>
          <div className="actions row">
            <Button variant="danger" onClick={() => setAsking(true)}>Forget credentials</Button>
          </div>
        </>
      )}
      {asking && (
        <ConfirmDialog title={`Forget the credentials of ${app.name}?`} confirmLabel="Forget them" cancelLabel="Keep"
          onConfirm={forget} onCancel={() => setAsking(false)}>
          <p>{`This deletes ${count(names.length)} and cannot be undone.`}</p>
          <p>A reinstall makes new ones. App data that you kept may still expect the old ones and refuse the new.</p>
        </ConfirmDialog>
      )}
    </Panel>
  )
}
