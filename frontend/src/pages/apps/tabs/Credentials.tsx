import { useEffect, useRef, useState, type FormEvent } from 'react'
import { api, post, type Schemas } from '../../../api/client'
import { useAction } from '../../../api/useAction'
import { useApi } from '../../../api/useApi'
import { Button } from '../../../components/ui/Button'
import { ConfirmDialog } from '../../../components/ui/ConfirmDialog'
import { Panel } from '../../../components/ui/Panel'
import { ForgetCredentials } from '../ForgetCredentials'

type Cred = Schemas['CredentialOut']
const SHOWN_MS = 30_000

/** "just now", "5 min ago", "3 h ago", "2 d ago": when the stored value was last checked. */
function checkedAgo(ts: string, now = Date.now()): string {
  const t = Date.parse(ts)
  if (Number.isNaN(t)) return ''
  const s = Math.max(0, Math.round((now - t) / 1000))
  if (s < 60) return 'just now'
  if (s < 3600) return `${Math.floor(s / 60)} min ago`
  if (s < 86_400) return `${Math.floor(s / 3600)} h ago`
  return `${Math.floor(s / 86_400)} d ago`
}

interface Props {
  app: Schemas['AppDetail']
  busy: boolean
  onJob: (jobId: number) => void
}

/**
 * The app's secrets as a table of facts: no value is ever in the list. Reveal shows one
 * for 30 s, held in that row's state only and never logged; Reveal, Rotate and a new value go through
 * the client's re-auth path. The table is plain `.table` markup, not the Table primitive, because each
 * row keeps its accessible name (the secret's name) from the selector contract.
 *
 * the header is the secret's label, the technical id stays small beside it; a stored password the app
 * is known not to use says so instead of pretending; the value box and its Reveal/Hide toggle keep one size,
 * so revealing moves nothing.
 *
 * Check queues one login per stored value against the running app (credentials.verify); the job view
 * follows it and the tab reloads when it ends. Each stored value then says, muted, when it was last checked.
 */
export function Credentials({ app, busy, onJob }: Props) {
  const list = useApi<Schemas['CredentialsOut']>(`/api/apps/${app.id}/credentials`)
  const check = useAction()
  const verify = () =>
    check.run(async () => {
      onJob((await post<Schemas['JobAccepted']>(`/api/apps/${app.id}/credentials/verify`)).job_id)
    })
  if (!app.installed) return <div className="stack"><p>Install this app from the store to manage its credentials.</p><ForgetCredentials app={app} /></div>
  if (list.error) return <p role="alert">{list.error}</p>
  const creds = list.data?.credentials ?? []
  return (
    <Panel title="Secrets" loading={!list.data} actions={list.data?.verifiable && (
      <Button size="sm" disabled={busy} onClick={() => void verify()}
        title="Try one login with each stored value against the running app">Check</Button>
    )}>
      {check.error && <p role="alert">{check.error}</p>}
      {list.data && creds.length === 0 && <p>This app has no managed secrets.</p>}
      {creds.length > 0 && (
        <div className="table-wrap" tabIndex={0} role="region" aria-label="Credentials">
          <table className="table app-creds">
            <thead><tr><th>Secret</th><th>Value</th><th>Actions</th></tr></thead>
            <tbody>
              {creds.map((c) => (
                <Secret key={c.name} appId={app.id} appName={app.name} cred={c} busy={busy} reload={list.reload} onJob={onJob} />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  )
}


function Secret({ appId, appName, cred: c, busy, reload, onJob }: {
  appId: string
  appName: string
  cred: Cred
  busy: boolean
  reload: () => void
  onJob: (jobId: number) => void
}) {
  const base = `/api/apps/${appId}/credentials/${c.name}`
  const { error, run } = useAction()
  const [value, setValue] = useState<string | null>(null)
  const [input, setInput] = useState('')
  const [asking, setAsking] = useState<'rotate' | 'reset' | null>(null)
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined)
  const hide = () => {
    clearTimeout(timer.current)
    setValue(null)
  }
  useEffect(() => () => clearTimeout(timer.current), [])

  const reveal = () =>
    run(async () => {
      const r = await post<Schemas['Revealed']>(`${base}/reveal`)
      setValue(r.value)
      clearTimeout(timer.current)
      timer.current = setTimeout(() => setValue(null), SHOWN_MS)
    })
  // Rotate, Re-harvest and a new value replace what is shown: hide it so the old one is never copied.
  const job = (path: string) =>
    run(async () => {
      hide()
      onJob((await post<Schemas['JobAccepted']>(path)).job_id)
      reload()
    })
  const enter = (action: 'current' | 'reset') =>
    run(async () => {
      const sent = input
      hide()
      setInput('') // cleared before the answer, so a failure never leaves the value on screen
      const r = await api<Schemas['SecretSaved']>(`/api/apps/${appId}/secrets/${c.name}`, {
        method: 'PUT', body: { value: sent, action },
      })
      if (r.job_id !== null) onJob(r.job_id)
      reload()
    })
  const submit = (e: FormEvent) => {
    e.preventDefault()
    void enter('current')
  }
  // Both stop the app and end the value in use, so both ask first.
  const replace = () => {
    const what = asking
    setAsking(null)
    void (what === 'reset' ? enter('reset') : job(`${base}/rotate`))
  }
  // Only an automatic link is written again after a rotation: an app with a manual or switched-off one keeps the old value.
  const byHand = [...new Set(c.links.filter((l) => l.mode !== 'auto').map((l) => l.consumer))]
  const served = [...new Set(c.links.map((l) => l.consumer))].filter((app) => !byHand.includes(app))
  // Such a value reaches the app only through its own hook: without a stored one the job refuses to start.
  const refused = !c.set && c.harvest === 'none'
  const noteId = `cred-note-${appId}-${c.name}`
  const stale = c.set && c.in_use === false
  const unconfirmed = c.set && c.in_use == null && c.kind === 'password'
  const facts = `${c.set ? 'set' : 'unset'}${c.rotated_at ? `, rotated ${c.rotated_at}` : ''}${
    c.links.length > 0 ? `, used by ${c.links.map((l) => `${l.consumer} (${l.capability})`).join(', ')}` : ''}`
  return (
    <tr aria-label={c.name}>
      <td className="wrap">
        {/* One sentence when read as text: "Label name (kind, harvest) set, rotated …, used by …". */}
        <strong className="app-cred-label">{c.label}</strong> <code className="app-cred-id">{c.name}</code>
        <span className="app-cred-facts">{` (${c.kind}, ${c.harvest}) ${facts}`}</span>
        {c.last_check && (
          <small className="app-cred-checked muted">
            {` Checked ${checkedAgo(c.last_check.at)}${c.last_check.verdict === 'unknown' ? ` (${c.last_check.reason})` : ''}`}
          </small>
        )}
        {stale && (
          <p id={noteId} className="app-cred-note" role="note">
            The app still uses its own password; StackHull's stored value is not applied. Enter the app's real password
            with <strong>Use as current value</strong>, or <strong>Rotate</strong> to let StackHull set a new one.
          </p>
        )}
        {unconfirmed && (
          <p id={noteId} className="app-cred-note muted" role="note">
            Not confirmed as the app's current password. If the app's login differs, enter it with <strong>Use as
            current value</strong>.
          </p>
        )}
      </td>
      <td className="wrap">
        {c.derived_from !== null && <p>{`${c.label} is derived from ${c.derived_from}.`}</p>}
        {c.derived_from === null && c.harvest === 'readback' && <p className="muted">Made by the app: rotate it inside the app, then Re-harvest.</p>}
        {c.derived_from === null && c.set && (
          <>
            <span className="app-cred-reveal">
              {value !== null ? (
                <input readOnly value={value} aria-label={`Revealed ${c.name}`} className="app-cred-value"
                  aria-describedby={stale || unconfirmed ? noteId : undefined} />
              ) : (
                <span className="app-cred-value app-cred-masked" aria-hidden="true">{'•'.repeat(12)}</span>
              )}
              <Button size="sm" className="app-cred-toggle" onClick={value === null ? () => void reveal() : hide}>
                {value === null ? 'Reveal' : 'Hide'}
              </Button>
              <Button size="sm" className="app-cred-toggle" disabled={value === null}
                onClick={() => { if (value !== null) void navigator.clipboard?.writeText(value) }}>Copy</Button>
            </span>
            {stale && <small className="app-cred-caption">Stored value, not in use by the app</small>}
          </>
        )}
      </td>
      <td className="wrap">
        {error && <p role="alert">{error}</p>}
        {c.derived_from === null && (
          <>
            <span className="actions row">
              {c.rotatable && <Button size="sm" disabled={busy} onClick={() => setAsking('rotate')}>Rotate</Button>}
              {c.harvest === 'readback' && (
                <Button size="sm" disabled={busy} onClick={() => void job(`${base}/reharvest`)}>Re-harvest</Button>
              )}
            </span>
            <form onSubmit={submit} className="app-cred-form">
              <label>
                {`New value for ${c.label}`}
                <input type="password" autoComplete="off" value={input} onChange={(e) => setInput(e.target.value)} />
              </label>
              <span className="actions row">
                <Button size="sm" type="submit" disabled={busy || input === ''}>Use as current value</Button>
                {c.rotatable && (c.harvest === 'preseed' || c.harvest === 'none') && (
                  <Button size="sm" disabled={busy || input === ''} onClick={() => setAsking('reset')}>Reset to this value</Button>
                )}
              </span>
            </form>
            {asking && (
              <ConfirmDialog title={asking === 'reset' ? `Reset ${c.label} of ${appName}?` : `Rotate ${c.label} of ${appName}?`}
                confirmLabel={asking === 'reset' ? 'Reset secret' : 'Rotate secret'} onConfirm={replace} onCancel={() => setAsking(null)}>
                {refused ? (
                  <p>
                    {`StackHull has no value stored for ${c.label}, so it could not put one back, and the job stops before it changes anything. `}
                    Enter the value the app uses now with <strong>Use as current value</strong> first.
                  </p>
                ) : <>
                <p>
                  {`${appName} restarts with ${asking === 'reset' ? 'the value you entered' : 'a new value that StackHull makes'}, and the value in use now stops working. `}
                  {c.set
                    ? 'If the app does not come up healthy with it, StackHull puts the value it has stored back. If that fails too, the app can stay down, and the job says which value it most likely holds.'
                    : 'StackHull has no earlier value stored, so there is nothing to put back: if the app does not come up healthy, it can stay down, and the job says what became of the new value.'}
                </p>
                <p>
                  {served.length > 0 && `These linked apps get the new value by themselves: ${served.join(', ')}. `}
                  {byHand.length > 0 && `These linked apps have to be changed by hand, their link is not automatic: ${byHand.join(', ')}. `}
                  Everything else that signs in with it needs the new value from you.
                </p>
                </>}
              </ConfirmDialog>
            )}
          </>
        )}
      </td>
    </tr>
  )
}
