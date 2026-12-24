import { post, type Schemas } from '../../api/client'
import { useAction } from '../../api/useAction'
import { useApi } from '../../api/useApi'
import { Button } from '../../components/ui/Button'
import { Toggle } from '../../components/ui/Field'
import { Panel } from '../../components/ui/Panel'
import { SettingRow } from '../../components/ui/SettingRow'

/** Exchange (ActiveSync) of the Stalwart mail server, on or off. Hidden where it does not apply (not installed, or older than 1.2). */
export function StalwartExchange({ busy, onJob }: { busy: boolean; onJob: (jobId: number) => void }) {
  const state = useApi<Schemas['ExchangeOut']>('/api/stalwart/exchange')
  const { error, pending, run } = useAction()
  const x = state.data
  if (state.error) return <p role="alert">{`The state of Exchange could not be read: ${state.error}`}</p>
  if (!x || !x.installed || !x.applicable) return null
  const off = busy || pending
  const set = (enabled: boolean) => void run(async () => {
    onJob((await post<Schemas['JobAccepted']>('/api/stalwart/exchange', { enabled })).job_id)
  })
  return (
    <Panel title="Exchange" id="stalwart-exchange" description="This switch works at once; it is not part of Save.">
      <SettingRow label="Exchange (ActiveSync)" id="exchange-enabled" group={x.enabled === null}
        help="Phones and Outlook can sync mail, contacts and calendar without IMAP. Stalwart restarts once, so mail is away for a moment. While it is on, the Exchange addresses of the mail host are open to the internet.">
        {x.enabled === null
          ? <><Button size="sm" disabled={off} onClick={() => set(true)}>Turn on</Button><Button size="sm" disabled={off} onClick={() => set(false)}>Turn off</Button></>
          : <Toggle checked={x.enabled} disabled={off} onChange={(e) => set(e.target.checked)} />}
      </SettingRow>
      {x.enabled === null && <p role="note">Stalwart did not say if Exchange is on.</p>}
      {!x.roles_current && <p role="note">The permissions Exchange needs are not up to date. Turning it on updates them first, with one more short restart.</p>}
      {error && <p role="alert">{error}</p>}
    </Panel>
  )
}
