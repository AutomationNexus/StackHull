import { useEffect, useId, useState } from 'react'
import { api, type Schemas } from '../../api/client'
import { useAction } from '../../api/useAction'
import { useApi } from '../../api/useApi'
import { modalProps, useModal } from '../useModal'
import { Alert } from '../ui/Alert'
import { Button } from '../ui/Button'
import { Disclosure } from '../ui/Disclosure'
import { EmptyState } from '../ui/EmptyState'
import { Select } from '../ui/Field'
import { Panel } from '../ui/Panel'
import { SettingRow } from '../ui/SettingRow'

type Grant = Schemas['GrantOut']

const DURATIONS = [
  { value: '15', label: '15 minutes' }, { value: '60', label: '1 hour' },
  { value: '240', label: '4 hours' }, { value: '1440', label: '24 hours' },
]

const clock = (iso: string): string => {
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
}

/** The minutes left until an expiry, re-read every 30 s so a page left open keeps counting down. */
function useLeft(expiresAt: string): number {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 30_000)
    return () => clearInterval(timer)
  }, [])
  return Math.max(0, Math.ceil((Date.parse(expiresAt) - now) / 60_000))
}

function Left({ expiresAt }: { expiresAt: string }) {
  const min = useLeft(expiresAt)
  const text = min >= 60 ? `${Math.floor(min / 60)}h ${String(min % 60).padStart(2, '0')}m left` : `${min} min left`
  return <span className="muted row-detail">{text}</span>
}

/**
 * Temporary access: a timed grant lets an installed tool reach every app on one stack network for 1m..24h.
 * The list shows each grant with its countdown and a Revoke; "Grant access" opens the form in a dialog.
 * The server checks every guard, so a refusal arrives as its own message; here only an empty form is blocked.
 */
export function NetGrants() {
  const list = useApi<Schemas['GrantList']>('/api/network/grants')
  const [adding, setAdding] = useState(false)
  const [ok, setOk] = useState<string | null>(null)
  const { error, run } = useAction()

  const done = (g: Grant) => {
    const reach = g.reachable_apps.join(', ') || 'no running app'
    setOk(`${g.tool} can now reach every app on ${g.network} (${reach}) until ${clock(g.expires_at)}`)
    setAdding(false)
    list.reload()
  }
  const revoke = (g: Grant) =>
    run(async () => {
      setOk(null)
      await api(`/api/network/grants/${g.id}`, { method: 'DELETE' })
      list.reload()
    })

  return (
    <Panel title="Temporary access" id="temporary-access" loading={!list.data && !list.error}
      description="Let one app reach the apps of another stack for a while."
      actions={<Button onClick={() => { setOk(null); setAdding(true) }}>Grant access</Button>}>
      {list.error && <p role="alert">{list.error}</p>}
      {error && <p role="alert">{error}</p>}
      {ok && <p role="status">{ok}</p>}
      {list.data?.grants.length === 0 && <EmptyState title="No active grants" />}
      {!!list.data?.grants.length && (
        <ul className="compact-rows" aria-label="Temporary access grants">
          {list.data.grants.map((g) => (
            <li key={g.id}>
              <span className="row-name">{`${g.tool} → ${g.app}`}</span>
              <span className="muted row-detail">{`every app on ${g.network}`}</span>
              <Left expiresAt={g.expires_at} />
              <span className="row-actions">
                <Button size="sm" variant="danger" aria-label={`Revoke ${g.tool} on ${g.network}`}
                  onClick={() => void revoke(g)}>Revoke</Button>
              </span>
            </li>
          ))}
        </ul>
      )}
      <Disclosure title="What a grant opens">
        <p>
          A grant lets one installed tool reach every app on another app&apos;s stack network for a bounded time: raw
          internal access, both ways, for the whole network. It ends when you revoke it or when its time is up.
        </p>
      </Disclosure>
      {adding && <GrantDialog onDone={done} onClose={() => setAdding(false)} />}
    </Panel>
  )
}

function GrantDialog({ onDone, onClose }: { onDone: (g: Grant) => void; onClose: () => void }) {
  const apps = useApi<Schemas['AppList']>('/api/apps?installed=true')
  const ref = useModal()
  const id = useId()
  const [tool, setTool] = useState('')
  const [app, setApp] = useState('')
  const [minutes, setMinutes] = useState('60')
  const { error, pending, run } = useAction()
  const options = [{ value: '', label: 'Choose an app' }, ...(apps.data?.apps ?? []).map((a) => ({ value: a.id, label: a.id }))]
  const invalid = tool !== '' && tool === app
  const grant = () =>
    run(async () => onDone(await api<Grant>('/api/network/grants', { method: 'POST', body: { tool, app, minutes: Number(minutes) } })))

  return (
    <dialog ref={ref} className="app-dialog" aria-labelledby={id} {...modalProps(pending, onClose)}>
      <h2 id={id}>Grant temporary access</h2>
      <form onSubmit={(ev) => { ev.preventDefault(); void grant() }}>
        <SettingRow label="Tool" id="grant-tool" help="The installed app that gets access.">
          <Select value={tool} options={options} onChange={(ev) => setTool(ev.target.value)} />
        </SettingRow>
        <SettingRow label="App" id="grant-app" help="Its whole stack network becomes reachable."
          error={invalid ? 'The tool and the app must be different apps.' : undefined}>
          <Select value={app} options={options} onChange={(ev) => setApp(ev.target.value)} />
        </SettingRow>
        <SettingRow label="For" id="grant-time">
          <Select value={minutes} options={DURATIONS} onChange={(ev) => setMinutes(ev.target.value)} />
        </SettingRow>
        <Alert tone="warn">
          This opens raw internal access, both ways, for the whole network: the tool reaches every app on it, not only the
          one you choose. It ends when you revoke it or when its time is up.
        </Alert>
        {(error ?? apps.error) && <p role="alert">{error ?? apps.error}</p>}
        <div className="actions">
          <Button onClick={onClose} disabled={pending}>Cancel</Button>
          <Button type="submit" variant="primary" busy={pending} disabled={!tool || !app || invalid}>Grant access</Button>
        </div>
      </form>
    </dialog>
  )
}
