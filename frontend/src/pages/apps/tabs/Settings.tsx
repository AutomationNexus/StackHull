import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api, post, type Schemas } from '../../../api/client'
import { useApi } from '../../../api/useApi'
import { AppFolders } from '../../../components/storage/AppFolders'
import { Button } from '../../../components/ui/Button'
import { ConfirmDialog } from '../../../components/ui/ConfirmDialog'
import { LockedValue } from '../../../components/ui/LockedValue'
import { Panel } from '../../../components/ui/Panel'
import { SettingsForm } from '../../../components/ui/SaveBar'
import { SettingRow } from '../../../components/ui/SettingRow'
import { Skeleton } from '../../../components/ui/Skeleton'
import { useSettingsForm, type SettingsSection } from '../../../hooks/useSettingsForm'
import { reveal } from '../../../lib/reveal'
import { AddressField } from '../fields/AddressField'
import { DeclaredSecrets, ExtraEnvFields, SettingsFields } from '../fields/EnvFields'
import { GpuField } from '../fields/GpuField'
import { LegacyPorts } from '../fields/LegacyPorts'
import { LoginField } from '../fields/LoginField'
import { LanConfirm, type LanHold } from '../fields/LanConfirm'
import {
  authOf, draftFrom, exposureOf, extraFrom, extraOut, fieldErrors, LAN_ACK, lanConfirmOf, message, networkFrom, networkOut, settingOut, strings, vpnFrom, vpnNotes, vpnOut,
  type Errors, type Extra, type NetworkDraft, type Row, type VpnDraft,
} from '../fields/model'
import { NetworkFields } from '../fields/NetworkFields'
import { asProfile, type Profile } from '../fields/profile'
import { UpdatePolicy } from '../fields/UpdatePolicy'
import { VpnFields } from '../fields/VpnFields'

interface Props {
  app: Schemas['AppDetail']
  busy: boolean
  onJob: (jobId: number) => void
  onChanged: () => void
  /** The id of the last job that ended; a change re-reads the views a job changes (never remounts the form). */
  ended?: number | null
  /** Tells the page whether there are unsaved edits, so it can ask before the tab is left. */
  onDirty?: (dirty: boolean) => void
}

/** The per-app settings: access, updates, the app's own options, folders, network and the advanced part. */
export function Settings({ app, busy, onJob, onChanged, ended = null, onDirty }: Props) {
  const url = `/api/apps/${app.id}`
  const preview = usePreview(app.id) // the install preview also carries the current exposure and login
  const options = useApi<Schemas['OptionsOut']>(`${url}/options`)
  const updates = useApi<Schemas['UpdateOut'][]>('/api/updates')
  const network = useApi<Row>(`${url}/options/network`)
  // The profile this page saved. It counts until the updates list is read again, and after that while the list has no
  // row for the app: pinning drops its row, and only the next update check brings one back.
  const [policy, setPolicy] = useState<{ at: unknown; profile: Profile | null } | null>(null)
  const exposure = useApi<Schemas['ExposureOut']>(`${url}/exposure`) // where the app is and each move's plan
  // A job changes what the exposure view says (the server clears `publish_legacy` inside the close-ports job, and
  // a move or its rollback changes the exposure), so the views are read again when it ends. Not a `key` on the
  // form: that would wipe the operator's drafts.
  const seen = useRef(ended)
  const { reload: reloadPreview } = preview
  const { reload: reloadExposure } = exposure
  useEffect(() => {
    if (seen.current === ended) return
    seen.current = ended
    reloadPreview()
    reloadExposure()
  }, [ended, reloadPreview, reloadExposure])
  if (!app.installed) return <p className="muted">Install this app from the store to change its settings.</p>
  // An error of a later read keeps the form: replacing it would throw away what is typed.
  const err = (!preview.data && preview.error) || (!options.data && options.error)
  if (err) return <p role="alert">{err}</p>
  const row = updates.data?.find((u) => u.app === app.id)
  const own = policy && (policy.at === updates.data || !row) ? policy.profile : null
  if (!preview.data || !options.data || (!exposure.data && !exposure.error)) return <div aria-busy="true"><p className="muted">Loading settings...</p><Skeleton lines={4} /></div>
  return (
    <Form {...{ app, busy, onJob, onChanged, onDirty }} preview={preview.data}
      options={options.data} profile={own ?? asProfile(row?.profile)} unchecked={updates.data !== undefined && !row && !own}
      network={network.data} networkError={network.error} exposure={exposure.data} settling={exposure.refreshing}
      onPolicy={(p) => setPolicy({ at: updates.data, profile: p })}
      reload={() => { preview.reload(); options.reload(); updates.reload(); exposure.reload(); network.reload() }} />
  )
}

function usePreview(id: string) {
  const [res, setRes] = useState<{ data?: Schemas['InstallPreview']; error?: string }>({})
  const [tick, setTick] = useState(0)
  useEffect(() => {
    let live = true
    post<Schemas['InstallPreview']>(`/api/apps/${id}/install/preview`)
      .then((data) => live && setRes({ data }))
      .catch((e: Error) => live && setRes((r) => ({ ...r, error: e.message })))
    return () => { live = false }
  }, [id, tick])
  const reload = useCallback(() => setTick((t) => t + 1), [])
  return { ...res, reload }
}

/** Everything the save bar covers. A manifest setting has a key of its own, so each one counts and resets by itself. */
type SetKey = `set:${string}`
type Values = NetworkDraft & { profile: Profile | null; gpu: string; vpn: VpnDraft; extra: Extra[] } & { [k: SetKey]: string | boolean | null }

const NETWORK_KEYS = ['v4', 'v6', 'attach', 'binds'] as const
const EMPTY: Row = {}
/** The operator said no to the LAN confirm: nothing was stored, and the edits stay. */
class NotConfirmed extends Error {}

const later = 'App options take effect when the app is redeployed.'

function Form({ app, busy, onJob, onChanged, onDirty, preview, options, profile, unchecked, network, networkError, exposure: view, settling, onPolicy, reload }: Omit<Props, 'ended'> & {
  preview: Schemas['InstallPreview']
  options: Schemas['OptionsOut']
  profile: Profile | null
  /** The updates list was read and has no row for this app. */
  unchecked: boolean
  network: Row | undefined
  networkError: string | undefined
  exposure: Schemas['ExposureOut'] | undefined
  /** The exposure view is being read again: its actions wait for the answer instead of acting on a stale one. */
  settling: boolean
  onPolicy: (profile: Profile | null) => void
  reload: () => void
}) {
  const url = `/api/apps/${app.id}`
  const caps = app.capabilities
  const stored = options.options
  const storedVpn = stored.vpn as Row | undefined
  const group = network ?? EMPTY
  const specs = useMemo(() => options.settings_schema ?? [], [options.settings_schema])
  const extraOn = options.extra_env_enabled ?? false
  const secrets = useMemo(() => options.extra_env_declared ?? [], [options.extra_env_declared])
  const saved = useMemo(() => ({
    profile, gpu: typeof stored.gpu === 'string' ? stored.gpu : 'none', vpn: vpnFrom(stored.vpn as Row | undefined),
    extra: extraFrom(stored.extra_env, secrets), ...networkFrom(group),
    ...Object.fromEntries(Object.entries(draftFrom(specs, stored.settings as Row | undefined)).map(([k, v]) => [`set:${k}`, v])),
  }) as Values, [profile, stored, group, specs, secrets])

  const [errors, setErrors] = useState<Errors>({}) // per API path, from the options save
  const [netErrors, setNetErrors] = useState<Errors>({})
  const [error, setError] = useState<string | null>(null) // of an action with its own button
  const [joining, setJoining] = useState<string | null>(null)
  const [hold, setHold] = useState<(LanHold & { answer: (yes: boolean) => void }) | null>(null) // a LAN subnet that holds the StackHull network
  const [note, setNote] = useState<{ changed: string[]; pending: boolean } | null>(null)
  const [networkSaves, setNetworkSaves] = useState(0)
  const lanRef = useRef<HTMLInputElement>(null)
  const tunnel = useApi<Schemas['SharedVpnOut']>('/api/vpn') // the members, for the restart count
  const auth = authOf(preview.auth)
  const exposure = exposureOf(preview.exposure)

  /** The server takes a part of the options as it is: a key that is not sent keeps its value. */
  async function putOptions(body: Row) {
    const r = await api<Schemas['OptionsSaved']>(`${url}/options`, { method: 'PUT', body })
    setNote((n) => ({ changed: [...new Set([...(n?.changed ?? []), ...r.changed])], pending: (n?.pending ?? false) || r.pending_redeploy }))
  }
  /** The body is held while the operator is asked, and sent again as it was plus the acknowledgement, never rebuilt from the form. */
  async function putVpn(v: Values) {
    const body: Row = { vpn: vpnOut(v.vpn) }
    try {
      await putOptions(body)
    } catch (e) {
      const paths = lanConfirmOf(e)
      if (!paths) throw e
      const yes = await new Promise<boolean>((answer) => setHold({ paths, body, answer }))
      setHold(null)
      if (!yes) throw new NotConfirmed()
      await putOptions({ ...body, acknowledge: LAN_ACK }) // refused again: an error, not a second question
    }
  }
  const optionErrors = (e: unknown) => { setErrors(fieldErrors(e)); return {} }
  const sections: SettingsSection<Values>[] = [
    {
      id: 'app-updates', label: 'Updates', keys: ['profile'],
      save: async (v) => {
        const r = await api<Schemas['PolicyOut']>(`/api/updates/policy/${app.id}`, { method: 'PUT', body: { profile: v.profile } })
        const profile = asProfile(r.profile) ?? v.profile
        onPolicy(profile)
        return { profile }
      },
    },
    {
      id: 'app-options', label: 'Options', keys: specs.map((s): SetKey => `set:${s.key}`), consequence: later, fieldErrors: optionErrors,
      save: (v, keys) => putOptions({
        settings: Object.fromEntries(specs.filter((s) => keys.includes(`set:${s.key}`)).map((s) => [s.key, settingOut(s, v[`set:${s.key}`])])),
      }),
    },
    {
      id: 'app-vpn', label: 'VPN', keys: ['vpn'], consequence: later, save: putVpn,
      fieldErrors: (e) => {
        setErrors(e instanceof NotConfirmed ? { 'vpn.lan_subnets': ['Not saved: the subnet was not confirmed.'] } : fieldErrors(e))
        return {}
      },
    },
    {
      id: 'app-advanced', label: 'Advanced', keys: ['gpu', 'extra'], consequence: later, fieldErrors: optionErrors,
      save: async (v, keys) => {
        await putOptions({ ...(keys.includes('gpu') && { gpu: v.gpu }), ...(keys.includes('extra') && { extra_env: extraOut(v.extra) }) })
        return { extra: v.extra.map((e) => (e.secret ? { name: e.name, secret: true, ...(e.declared && { declared: e.declared }) } : e)) } // a typed secret is not kept; not `writeOnly`, which would hide the saved names too
      },
    },
    { // last: it redeploys the app, which then also takes the options saved above (see `networkFirst` for the one exception)
      id: 'app-network', label: 'Network', keys: NETWORK_KEYS, consequence: 'Network changes redeploy the app right away.',
      fieldErrors: (e) => { setNetErrors(fieldErrors(e)); return {} },
      save: async (v) => {
        const r = await api<{ job_id: number | null }>(`${url}/options/network`, { method: 'PUT', body: networkOut(group, v) })
        setNetworkSaves((n) => n + 1)
        if (r.job_id === null) return
        onJob(r.job_id)
        setNote((n) => n && { ...n, pending: false })
      },
    },
  ]
  // The server refuses the VPN while the app still has a static address or extra networks, so a save that turns the VPN
  // on and clears one of them sends Network first. The other way round (VPN off, then an address) needs the VPN first.
  const [networkFirst, setNetworkFirst] = useState(false)
  const isNetwork = (s: SettingsSection<Values>) => s.id === 'app-network'
  const ordered = networkFirst ? [...sections.filter(isNetwork), ...sections.filter((s) => !isNetwork(s))] : sections
  const form = useSettingsForm<Values>({ saved, sections: ordered, onSaved: reload })
  const { values, dirty } = form
  const clears = (['v4', 'v6', 'attach'] as const).some((k) => form.changed(k) && values[k].trim() === '')
  const wanted = storedVpn?.enabled !== true && values.vpn.enabled && clears
  if (networkFirst !== wanted) setNetworkFirst(wanted)
  useEffect(() => {
    onDirty?.(dirty)
    return () => onDirty?.(false)
  }, [dirty, onDirty])

  function run() {
    setErrors({})
    setNetErrors({})
    setNote(null)
    setError(null)
    return form.save()
  }
  /** Turning the VPN on or off joins or leaves the shared VPN, which recreates it: name the restart cost before the save. */
  async function save() {
    if (busy || form.status === 'saving' || joining) return false
    const was = storedVpn?.enabled === true
    if (!form.changed('vpn') || was === values.vpn.enabled) return run()
    const n = new Set([...(tunnel.data?.members ?? []), ...(tunnel.data?.deployed ?? []), app.id]).size
    setJoining(`${app.name} ${was ? 'leaves' : 'joins'} the shared VPN: ${n} ${n === 1 ? 'app restarts' : 'apps restart'} when it is redeployed, because the shared VPN container is recreated.`)
    return false
  }
  const guarded = async (fn: () => Promise<void>) => {
    setError(null)
    try { await fn() } catch (e) { setError(message(e)) }
  }
  /** Move the app to another exposure (the picker and the legacy-ports notice share it); the panel follows the job. */
  const moveTo = async (to: string, acknowledge: string[]) => {
    const r = await api<Schemas['JobAccepted']>(`${url}/exposure`, { method: 'PUT', body: { exposure: to, acknowledge } })
    onJob(r.job_id)
    reload()
    onChanged()
  }

  const hasGpu = caps.includes('gpu')
  const hasVpn = caps.includes('vpn')
  const index = [
    ['app-access', 'Access'], ['app-updates', 'Updates'], ...(specs.length > 0 ? [['app-options', 'Options']] : []), ['app-folders', 'Folders'],
    ['app-network', 'Network'], ...(hasGpu || extraOn ? [['app-advanced', 'Advanced']] : []),
  ]
  const bar = { ...form, save, consequence: busy ? 'A job is running for this app. Save when it has ended.' : form.consequence }

  return (
    <div className="app-settings">
      <nav className="app-settings-index" aria-label="On this page">
        <ul>
          {index.map(([id, label]) => (
            <li key={id}><a href={`#${id}`} onClick={(e) => { e.preventDefault(); reveal(id) }}>{label}</a></li>
          ))}
        </ul>
      </nav>
      <SettingsForm form={bar} label="App settings">
        {error && <p role="alert">{error}</p>}
        <Panel title="Access" id="app-access">
          {view && (
            <AddressField name={app.name} view={view} busy={busy || settling} onMove={moveTo} />
          )}
          {view?.publish_legacy && (view.legacy_ports?.length ?? 0) > 0 && (
            <LegacyPorts app={app.id} name={app.name} ports={view.legacy_ports ?? []} busy={busy || settling}
              lan={view.options.find((o) => o.exposure === 'lan')}
              onMove={moveTo}
              onClose={async () => {
                // the shared client already handles a 403 reauth_required (one dialog, one retry)
                const r = await post<Schemas['JobAccepted']>(`${url}/ports/close`)
                onJob(r.job_id)
                reload()
                onChanged()
              }} />
          )}
          <LoginField name={app.name} auth={auth} exposure={exposure.mode} mode={auth.mode}
            onSet={async (mode) => { await api(`${url}/auth-mode`, { method: 'PUT', body: { mode } }); reload(); onChanged() }} />
        </Panel>
        <Panel title="Updates" {...form.section('app-updates')}>
          {app.group === 'builtin' ? (
            <SettingRow label="Update profile" group locked help="StackHull updates this app together with itself.">
              <LockedValue>Follows the StackHull release</LockedValue>
            </SettingRow>
          ) : (
            <UpdatePolicy value={values.profile} stored={saved.profile} changed={form.changed('profile')} disabled={busy} unchecked={unchecked}
              onChange={(v) => form.set('profile', v)} />
          )}
        </Panel>
        {specs.length > 0 && (
          <Panel title="Options" {...form.section('app-options')}>
            <SettingsFields specs={specs} errors={errors} changed={(k) => form.changed(`set:${k}`)}
              draft={Object.fromEntries(specs.map((s) => [s.key, values[`set:${s.key}`]]))} onChange={(k, v) => form.set(`set:${k}`, v)} />
          </Panel>
        )}
        <Panel title="Folders" id="app-folders">
          <AppFolders folders={app.folders ?? []} installed={app.installed} custom={app.group === 'custom'} />
        </Panel>
        <Panel title="Network" {...form.section('app-network')}>
          {app.vpn_unsupported && (
            <SettingRow label="VPN" group locked help={`Can't run behind a VPN: ${app.vpn_unsupported}`}><LockedValue>Off</LockedValue></SettingRow>
          )}
          {hasVpn && (
            <div id="app-vpn" className="app-vpn">
              {form.section('app-vpn').error && <p role="alert">{form.section('app-vpn').error}</p>}
              {/* off: an edit of the LAN ranges behind it would not be sent, so it is not kept either */}
              <VpnFields value={values.vpn} stored={storedVpn} errors={errors} lanRef={lanRef} notes={vpnNotes(app.id, app.binds, exposure)}
                onChange={(v) => form.set('vpn', v.enabled ? v : { ...v, f: saved.vpn.f })} />
              {hold && (
                <LanConfirm paths={hold.paths} subnets={strings((hold.body.vpn as Row | undefined)?.lan_subnets)} busy={busy}
                  onConfirm={() => hold.answer(true)} onCancel={() => { hold.answer(false); lanRef.current?.focus() }} />
              )}
            </div>
          )}
          {network && (
            <NetworkFields key={networkSaves} app={app.id} stored={network} value={values} errors={netErrors} busy={busy}
              changed={form.changed} onChange={(k, v) => form.set(k, v as Values[typeof k])} />
          )}
          {!network && networkError && <p role="alert">{networkError}</p>}
        </Panel>
        {(hasGpu || extraOn) && (
          <Panel title="Advanced" {...form.section('app-advanced')}>
            {hasGpu && <GpuField value={values.gpu} modes={options.gpu_modes} errors={errors} onChange={(v) => form.set('gpu', v)} />}
            {extraOn && secrets.length > 0 && (
              <DeclaredSecrets secrets={secrets} rows={values.extra} saved={saved.extra} errors={errors} onChange={(v) => form.set('extra', v)} />
            )}
            {extraOn && <ExtraEnvFields rows={values.extra} errors={errors} onChange={(v) => form.set('extra', v)} />}
          </Panel>
        )}
        {note && (
          <div className="pending-note">
            <p role="status">{note.changed.length === 0 ? 'Nothing changed.' : `Saved: ${note.changed.join(', ')}.`}</p>
            {note.pending && (
              <>
                <p>Saved settings take effect when the app is redeployed.</p>
                <Button variant="primary" disabled={busy}
                  onClick={() => void guarded(async () => { onJob((await post<Schemas['JobAccepted']>(`${url}/redeploy`)).job_id); setNote({ ...note, pending: false }) })}>
                  Apply now
                </Button>
              </>
            )}
          </div>
        )}
      </SettingsForm>
      {joining && (
        <ConfirmDialog title="Change the VPN tunnel?" confirmLabel="Confirm and save"
          onConfirm={() => { setJoining(null); void run() }} onCancel={() => setJoining(null)}>
          <p>{joining}</p>
        </ConfirmDialog>
      )}
    </div>
  )
}
