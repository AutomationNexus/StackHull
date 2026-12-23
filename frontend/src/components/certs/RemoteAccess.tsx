import { useMemo, useRef, useState } from 'react'
import { Link } from 'react-router'
import { api, type Schemas } from '../../api/client'
import { useApi } from '../../api/useApi'
import { useSettingsForm } from '../../hooks/useSettingsForm'
import { Badge } from '../ui/Badge'
import { Button } from '../ui/Button'
import { CopyButton } from '../ui/CopyButton'
import { Disclosure } from '../ui/Disclosure'
import { Input, Toggle } from '../ui/Field'
import { Panel } from '../ui/Panel'
import { SettingsForm } from '../ui/SaveBar'
import { SettingRow } from '../ui/SettingRow'
import { checkUnicastV4 } from './addresses'
import { EntryList } from './EntryList'
import { byField, check, formOf, refused, type RemoteForm } from './remoteAccessForm'

type Status = Schemas['RemoteAccessStatus']
type Edge = Schemas['EdgeSettingsResponse']

/**
 * The built-in remote access listener (`edge.remote_access`). StackHull listens on one LAN address and serves the panel
 * to the edge addresses it is told, for a site reached through another site's edge. The form is saved together as one
 * `PUT /api/settings/edge`; the client asks for the password again on its own when the last sign-in is too old, and a
 * cancelled prompt is shown as the failure it is. The status is read apart, from the running listener, so it shows
 * what is true now and not what was typed.
 */
export function RemoteAccess() {
  const status = useApi<Status>('/api/edge/remote-access', { focusRefresh: true })
  const edge = useApi<Edge>('/api/settings/edge')
  if (!status.data) return status.error ? <p role="alert">{status.error}</p> : <Panel title="Status" loading>{null}</Panel>
  // Whether it may change is known only from the edge settings: until they are there the form stays locked.
  const reason = !edge.data ? 'These settings could not be read, so nothing can change here. Press Check again.'
    : (edge.data.read_only ?? []).includes('remote_access') ? edge.data.read_only_reasons?.remote_access ?? 'This setting cannot change now.'
      : undefined
  return (
    <>
      <Panel title="Status" id="remote-status" actions={<Button size="sm" busy={status.fetching}
        onClick={() => { status.reload(); if (!edge.data) edge.reload() }}>Check again</Button>}>
        <span className="remote-state" aria-live="polite">
          {!status.data.enabled && <Badge dot>Off</Badge>}
          {status.data.enabled && status.data.bound && <Badge tone="ok" dot>{`Listening on ${status.data.bind}:${status.data.port}`}</Badge>}
          {status.data.enabled && !status.data.bound && <Badge tone="warn" dot>Not listening</Badge>}
          {status.data.enabled && !status.data.bound && status.data.error && <span className="muted">{status.data.error}</span>}
        </span>
        {status.error && <p role="alert">{status.error}</p>}
      </Panel>
      {edge.error && <p role="alert">{edge.error}</p>}
      {edge.data || edge.error
        ? <Editor status={status.data} reason={reason} onSaved={status.reload} />
        : <Panel title="Listener" loading>{null}</Panel>}
      <EdgeSite status={status.data} />
    </>
  )
}

function Editor({ status, reason, onSaved }: { status: Status; reason?: string; onSaved: () => void }) {
  const saved = useMemo(() => formOf(status, status.suggested_bind), [status])
  const draft = useRef<string | null>(null) // why the typed edge address can't join the list
  const [round, setRound] = useState(0) // Discard starts the list anew, so a typed address goes too
  const locked = reason !== undefined
  const form = useSettingsForm<RemoteForm>({
    saved,
    onSaved,
    validate: (v) => {
      const r = check(v)
      return { ...('problems' in r ? byField(r.problems) : {}), ...(draft.current ? { allow: draft.current } : {}) }
    },
    sections: [{
      id: 'remote-access', label: 'Remote access', keys: ['enabled', 'bind', 'port', 'allow', 'allow_public'],
      save: async (v) => {
        const r = check(v)
        if ('problems' in r) return // validate has already stopped this
        const back = await api<Edge | undefined>('/api/settings/edge', { method: 'PUT', body: { remote_access: r.body } })
        return formOf(back?.values?.remote_access ?? r.body, status.suggested_bind)
      },
      fieldErrors: (e) => byField(refused(e)),
    }],
  })
  const discard = () => { form.discard(); draft.current = null; setRound((n) => n + 1) }
  const v = form.values
  return (
    <SettingsForm form={{ ...form, discard }} label="Remote access settings">
      <Panel title="Listener" {...form.section('remote-access')}
        description="Lets another site's edge reach this panel over your network, for a site that has no domain of its own.">
        {locked && <p className="muted" role="note">{reason}</p>}
        <SettingRow label="Enable remote access" id="enable-remote-access" locked={locked} {...form.row('enabled')}
          help="StackHull listens on one LAN address and serves the panel to the edge addresses you list, and to no one else.">
          <Toggle checked={v.enabled} disabled={locked} onChange={(e) => form.set('enabled', e.target.checked)} />
        </SettingRow>
        <SettingRow label="Listen address" id="listen-address" locked={locked} {...form.row('bind')}
          help={status.bind || !status.suggested_bind
            ? "A LAN address of this host, the one the edge site's proxy connects to."
            : "A LAN address of this host. Filled in from this host's main network address; change it if the edge reaches another one."}>
          <Input value={v.bind} placeholder="192.168.1.20" disabled={locked} autoComplete="off" spellCheck={false}
            onChange={(e) => form.set('bind', e.target.value)} />
        </SettingRow>
        <SettingRow label="Port" id="remote-port" locked={locked} {...form.row('port')}
          help="Use 1024 or higher. It cannot be the panel's own port or an edge port.">
          <Input value={v.port} inputMode="numeric" disabled={locked} autoComplete="off" onChange={(e) => form.set('port', e.target.value)} />
        </SettingRow>
        <EntryList key={round} label="Allowed edge addresses" id="edge-addresses" noun="edge address" placeholder="192.168.1.1" values={v.allow}
          check={checkUnicastV4} locked={locked} {...form.row('allow')} onChange={(x) => form.set('allow', x)}
          onProblem={(p) => { draft.current = p }}
          help="The machines allowed to connect. Anything on one of them is trusted as the edge proxy, so list dedicated edge hosts only. Every other address is dropped." />
        <SettingRow label="Allow public addresses" id="allow-public-addresses" locked={locked} {...form.row('allow_public')}
          help="Only for a listen address or edge that is not on a private network. The hop from the edge to StackHull is plain HTTP, so anyone on the path can read it. Prefer a private network or a VPN.">
          <Toggle checked={v.allow_public} disabled={locked} onChange={(e) => form.set('allow_public', e.target.checked)} />
        </SettingRow>
      </Panel>
    </SettingsForm>
  )
}

/** What the listener serves, and the command for the other site. */
function EdgeSite({ status }: { status: Status }) {
  return (
    <Panel title="On the edge site" id="edge-site">
      {status.hosts.length > 0 ? (
        <p>
          {'The panel answers on '}
          {status.hosts.map((h, i) => <span key={h}>{i > 0 && ', '}<code>{h}</code></span>)}
          {' through this listener. To serve more names, add them in '}<Link to="/settings/domain#panel-hosts">Panel hosts</Link>.
        </p>
      ) : (
        <p className="muted">No panel host name is set yet. <Link to="/settings/domain">Set a domain</Link>, or add a name in Panel hosts there.</p>
      )}
      {status.enabled && status.route_hints.length > 0 ? (
        <>
          <p>Run this on the site whose edge forwards to this one. Its domain must match the name it serves.</p>
          <ul className="remote-commands" aria-label="Commands to run on the edge site">
            {status.route_hints.map((line) => (
              <li key={line}>
                <code>{line}</code>
                <CopyButton text={line} label={`Copy command: ${line}`} />
              </li>
            ))}
          </ul>
          {status.route_hints.some((l) => l.includes('<')) && <p className="muted">Replace the parts in angle brackets before you run it.</p>}
        </>
      ) : (
        <p className="muted">Turn remote access on and save to get the command to run on the edge site.</p>
      )}
      <Disclosure title="How it works">
        <p>
          The other site has the domain and the certificates. Its edge forwards the names above to the listen address and
          port, and this panel trusts what it forwards. The other site must reach this host over a private network or a VPN.
        </p>
      </Disclosure>
    </Panel>
  )
}
