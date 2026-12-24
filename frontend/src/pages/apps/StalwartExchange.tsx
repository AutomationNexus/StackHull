import { useState } from 'react'
import { post, type Schemas } from '../../api/client'
import { useAction } from '../../api/useAction'
import { useApi } from '../../api/useApi'
import { Button } from '../../components/ui/Button'
import { ConfirmDialog } from '../../components/ui/ConfirmDialog'
import { Toggle } from '../../components/ui/Field'
import { Panel } from '../../components/ui/Panel'
import { SettingRow } from '../../components/ui/SettingRow'

/** Exchange (ActiveSync) of the Stalwart mail server, on or off. Hidden where it does not apply (not installed, or older than 1.2). */
export function StalwartExchange({ busy, onJob }: { busy: boolean; onJob: (jobId: number) => void }) {
  const state = useApi<Schemas['ExchangeOut']>('/api/stalwart/exchange')
  const { error, pending, run } = useAction()
  const [asking, setAsking] = useState(false)
  const x = state.data
  if (state.error) return <p role="alert">{`The state of Exchange could not be read: ${state.error}`}</p>
  if (!x || !x.installed || !x.applicable) return null
  const off = busy || pending
  const send = async (enabled: boolean) => (await post<Schemas['JobAccepted']>('/api/stalwart/exchange', { enabled })).job_id
  const turnOff = () => void run(async () => onJob(await send(false)))
  const turnOn = async () => {
    const id = await send(true)
    setAsking(false)
    onJob(id)
  }
  return (
    <Panel title="Exchange" id="stalwart-exchange" description="This switch works at once; it is not part of Save.">
      <SettingRow label="Exchange (ActiveSync)" id="exchange-enabled" group={x.enabled === null}
        help="Phones and Outlook can sync mail, contacts and calendar without IMAP. Stalwart restarts once, so mail is away for a moment. While it is on, the Exchange addresses of the mail host are open to the internet.">
        {x.enabled === null
          ? <><Button size="sm" disabled={off} onClick={() => setAsking(true)}>Turn on</Button><Button size="sm" disabled={off} onClick={turnOff}>Turn off</Button></>
          : <Toggle checked={x.enabled} disabled={off} onChange={(e) => (e.target.checked ? setAsking(true) : turnOff())} />}
      </SettingRow>
      {x.enabled === null && <p role="note">Stalwart did not say if Exchange is on.</p>}
      {!x.roles_current && <p role="note">The permissions Exchange needs are not up to date. Turning it on updates them first, with one more short restart.</p>}
      {error && <p role="alert">{error}</p>}
      {asking && (
        <ConfirmDialog title="Turn on Exchange?" confirmLabel="Turn on Exchange" onConfirm={turnOn} onCancel={() => setAsking(false)}>
          <p>The Exchange addresses of the mail host become open to the internet. They use the mail passwords, not the StackHull login.</p>
          <p>Stalwart restarts once, so mail is away for a moment. StackHull may ask for your password first.</p>
        </ConfirmDialog>
      )}
    </Panel>
  )
}
