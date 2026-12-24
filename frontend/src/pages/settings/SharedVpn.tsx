import { useRef, useState } from 'react'
import { api, post, type Schemas } from '../../api/client'
import { useAction } from '../../api/useAction'
import { useApi } from '../../api/useApi'
import { JobView } from '../../components/JobView'
import { Badge } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { ConfirmDialog } from '../../components/ui/ConfirmDialog'
import { EmptyState } from '../../components/ui/EmptyState'
import { LeaveGuard } from '../../components/ui/LeaveGuard'
import { PageHeader } from '../../components/ui/PageHeader'
import { Panel } from '../../components/ui/Panel'
import { VpnTargetCheck } from '../../components/vpn/VpnTargetCheck'
import { sameValue } from '../../hooks/useSettingsForm'
import { LanConfirm, type LanHold } from '../apps/fields/LanConfirm'
import { fieldErrors, LAN_ACK, lanConfirmOf, message, strings, tunnelOut, vpnFrom, type Errors, type Row } from '../apps/fields/model'
import { VpnFields } from '../apps/fields/VpnFields'

type Tunnel = Schemas['SharedVpnOut']

/**
 * The one shared VPN tunnel: its state, members and redeploy, then its settings. The settings keep their own button
 * instead of the save bar: write-only credentials go out in the same call, and a LAN subnet that would skip the VPN
 * holds that exact body until it is confirmed.
 */
export function SharedVpn() {
  const vpn = useApi<Tunnel>('/api/vpn')
  const [jobId, setJobId] = useState<number | null>(null)
  const [confirm, setConfirm] = useState(false)
  const [note, setNote] = useState<string | null>(null) // kept here: a save that changes the options remounts the form
  const { error, pending, run } = useAction()
  const t = vpn.data
  const all = t ? [...new Set([...t.members, ...t.deployed])].sort() : []
  const check = () =>
    run(async () => {
      setJobId((await post<Schemas['JobAccepted']>('/api/vpn/verify')).job_id)
    })
  const redeploy = async () => {
    setJobId((await post<Schemas['JobAccepted']>('/api/vpn/redeploy')).job_id)
    setConfirm(false)
  }
  return (
    <div className="stack nu-page">
      <PageHeader title="Shared VPN"
        summary="One VPN tunnel that apps join from their Settings tab. Credentials are write-only: the panel only says whether one is saved." />
      {(vpn.error ?? error) && <p role="alert">{vpn.error ?? error}</p>}
      <Panel title="Tunnel state" loading={!t && !vpn.error}>
        {t && (
          <>
            <p>
              <Badge tone={t.running ? 'ok' : 'warn'} dot>{t.running ? 'running' : 'not running'}</Badge>{' '}
              {t.pending_redeploy && <span className="muted">Saved settings reach the tunnel when it is redeployed.</span>}
            </p>
            {t.problems.length > 0 && (
              <ul aria-label="Not set up yet">
                {t.problems.map((p) => <li key={p.path + p.message}>{`${p.path.replace(/^vpn\./, '')}: ${p.message}`}</li>)}
              </ul>
            )}
            <ul className="nu-list" aria-label="Members">
              {all.map((a) => (
                <li key={a} className="nu-row">
                  <strong className="nu-name">{a}</strong>{' '}
                  <span className="muted">{memberState(t, a)}</span>
                </li>
              ))}
            </ul>
            {all.length === 0 && <EmptyState title="No app is on the shared VPN yet.">An app joins from its own Settings tab.</EmptyState>}
            <div className="actions row">
              <Button disabled={jobId !== null || confirm} onClick={() => setConfirm(true)}>Redeploy shared VPN</Button>
              <Button disabled={jobId !== null || !t.running} busy={pending} onClick={() => void check()}
                title="Checks that every app on the VPN goes out through the tunnel and leaks nothing">Check for leaks</Button>
            </div>
            <VpnTargetCheck disabled={jobId !== null || !t.running} onStarted={setJobId} />
          </>
        )}
      </Panel>
      {jobId !== null && <JobView key={jobId} jobId={jobId} onEnd={() => { setJobId(null); vpn.reload() }} />}
      {t && confirm && (
        <ConfirmDialog title="Redeploy the shared VPN?" confirmLabel="Confirm redeploy" tone="primary" onConfirm={redeploy} onCancel={() => setConfirm(false)}>
          {`Redeploying recreates the shared VPN container: ${restarts(t.deployed.length)}.`}
        </ConfirmDialog>
      )}
      {t && (
        <Panel title="Tunnel settings" description="Saved together with Save tunnel; the running tunnel changes at its next redeploy.">
          <TunnelForm key={JSON.stringify(t.options)} stored={t.options} onSaved={(n) => { setNote(n); vpn.reload() }} />
          {note && <p role="status">{note}</p>}
        </Panel>
      )}
    </div>
  )
}

const restarts = (n: number) => `${n} ${n === 1 ? 'app restarts' : 'apps restart'}`

function memberState(t: Tunnel, a: string) {
  const member = t.members.includes(a), on = t.deployed.includes(a)
  if (member && on) return 'on the tunnel'
  return member ? 'joins at its next redeploy' : 'leaves at its next redeploy'
}

function TunnelForm({ stored, onSaved }: { stored: Row; onSaved: (note: string | null) => void }) {
  const [start] = useState(() => ({ ...vpnFrom(stored), enabled: true }))
  const [draft, setDraft] = useState(start)
  const [base, setBase] = useState(start) // the draft as it was last saved
  const sentDraft = useRef(start)
  // compared as they would be sent: a space at the end is no change, and the server's options stay the same with it
  const plain = (d: typeof draft) => tunnelOut({ ...d, creds: {} }, stored)
  const dirty = !sameValue(plain(draft), plain(base)) || Object.values(draft.creds).some(Boolean)
  const [errors, setErrors] = useState<Errors>({})
  const [error, setError] = useState<string | null>(null)
  const [lanConfirm, setLanConfirm] = useState<LanHold | null>(null) // a LAN subnet that holds the StackHull network, and the body refused
  const [saving, setSaving] = useState(false) // a save is in flight: the state disables the button, the ref also blocks a second submit in the same tick
  const inFlight = useRef(false)
  const lanRef = useRef<HTMLInputElement>(null) // focus goes back here when the LAN confirm is dismissed
  /**
   * `again` is the body a LAN confirm held: it is re-sent as it was, plus the acknowledgement, never rebuilt from the
   * form. One request at a time: the first submit clears the typed credentials from the draft, so a second one would
   * go out without them and its refusal would replace the held body.
   */
  async function save(again?: Row) {
    if (inFlight.current) return
    inFlight.current = true
    setSaving(true)
    const body = again ? { ...again, acknowledge: LAN_ACK } : tunnelOut(draft, stored)
    if (!again) sentDraft.current = { ...draft, creds: {} } // without the credentials, for the reason below
    setDraft((d) => ({ ...d, creds: {} })) // write-only: never held after the submit, except in a refused body awaiting its confirm
    setLanConfirm(null)
    setErrors({})
    onSaved(null)
    setError(null)
    try {
      const r = await api<Schemas['SharedVpnSaved']>('/api/vpn', { method: 'PUT', body })
      setBase(sentDraft.current)
      onSaved(r.changed.length === 0 ? 'Nothing changed.'
        : `Saved: ${r.changed.join(', ')}.${r.pending_redeploy ? ' Redeploy the shared VPN to apply it.' : ''}`)
    } catch (e) {
      const paths = again ? null : lanConfirmOf(e) // a refusal of the acknowledged retry is an error, not a second question
      if (paths) return setLanConfirm({ paths, body }) // a confirmation, not a failure: no banner
      const f = fieldErrors(e)
      setErrors(f)
      if (!Object.keys(f).length) setError(message(e))
    } finally {
      inFlight.current = false
      setSaving(false)
    }
  }
  return (
    <form aria-label="Shared VPN settings"
      onSubmit={(e) => { e.preventDefault(); if (!lanConfirm) void save() }}>
      <LeaveGuard when={dirty} message="The VPN tunnel settings are not saved." />
      <VpnFields tunnel value={draft} stored={stored} errors={errors} onChange={setDraft} lanRef={lanRef} />
      {error && <p role="alert">{error}</p>}
      <div className="actions"><Button type="submit" variant="primary" disabled={saving || lanConfirm !== null}>Save tunnel</Button></div>
      {lanConfirm && (
        <LanConfirm paths={lanConfirm.paths} subnets={strings(lanConfirm.body.lan_subnets)} busy={saving}
          onConfirm={() => void save(lanConfirm.body)} onCancel={() => { setLanConfirm(null); lanRef.current?.focus() }} />
      )}
    </form>
  )
}
