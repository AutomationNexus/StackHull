import { useMemo, useState } from 'react'
import { Link } from 'react-router'
import { api, ApiError, type Schemas } from '../../api/client'
import { useAction } from '../../api/useAction'
import { useApi } from '../../api/useApi'
import { checkHost, checkUnicastV4 } from '../../components/certs/addresses'
import { runDnsChecks } from '../../components/certs/dnsChecks'
import { EdgeState } from '../../components/certs/EdgeState'
import { EntryList } from '../../components/certs/EntryList'
import { entryPointMap, entryPointProblem, entryPointsOf, portOf, type EntryPoint } from '../../components/certs/entryPoints'
import { StatusDot, type Tone } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { Disclosure } from '../../components/ui/Disclosure'
import { Input, Toggle } from '../../components/ui/Field'
import { PageHeader } from '../../components/ui/PageHeader'
import { Panel } from '../../components/ui/Panel'
import { SettingsForm } from '../../components/ui/SaveBar'
import { SettingRow } from '../../components/ui/SettingRow'
import { useSettingsForm } from '../../hooks/useSettingsForm'
import { focusAfterRemove } from '../../lib/focusAfterRemove'

type Edge = Schemas['EdgeSettingsResponse']

/** Domain: the panel's address on the internet and what the edge (Traefik) serves beside the apps. */
export function Domain() {
  const edge = useApi<Edge>('/api/settings/edge')
  return (
    <div className="stack">
      <PageHeader title="Domain" summary="The domain of the panel and the apps, and who may forward to the panel." />
      {edge.error && <p role="alert">{edge.error}</p>}
      {edge.data ? <Fields edge={edge.data} onSaved={edge.reload} /> : !edge.error && <Panel title="Domain" loading>{null}</Panel>}
      {edge.data && <EdgeState key={edge.data.values.domain ?? ''} />}
    </div>
  )
}

interface Values {
  domain: string
  panel_host: string
  panel_hosts: string[]
  panel_proxies: string[]
  traefik_dashboard: boolean
  raw_tcp: boolean
  https_port: string
  lan_domain: string
  tcp_entrypoints: EntryPoint[]
}
type Key = keyof Values
const KEYS: Key[] = ['domain', 'panel_host', 'panel_hosts', 'panel_proxies', 'traefik_dashboard', 'raw_tcp', 'https_port', 'lan_domain', 'tcp_entrypoints']
const RESTARTS: Key[] = ['traefik_dashboard', 'raw_tcp', 'tcp_entrypoints', 'https_port']

const valuesOf = (v: Edge['values']): Values => ({
  domain: v.domain ?? '', panel_host: v.panel_host, panel_hosts: v.panel_hosts ?? [], panel_proxies: v.panel_proxies ?? [],
  traefik_dashboard: v.traefik_dashboard ?? false, raw_tcp: v.raw_tcp ?? false,
  https_port: String(v.https_port ?? 443), lan_domain: v.lan_domain ?? '', tcp_entrypoints: entryPointsOf(v.tcp_entrypoints),
})

/** One value the way `PUT /api/settings/edge` takes it. */
function wire(v: Values, key: Key): unknown {
  switch (key) {
    case 'domain': return v.domain.trim().toLowerCase()
    case 'panel_host': return v.panel_host.trim()
    case 'https_port': return Number(v.https_port)
    case 'lan_domain': return v.lan_domain.trim().toLowerCase() || null
    case 'tcp_entrypoints': return entryPointMap(v.tcp_entrypoints)
    default: return v[key]
  }
}

function consequence(changed: Key[]): string {
  return [
    changed.includes('https_port') && 'The panel and every app move to the new HTTPS port: change the forward on your router too.',
    changed.some((k) => RESTARTS.includes(k)) && 'Restarts Traefik once.',
  ].filter(Boolean).join(' ')
}

function Fields({ edge, onSaved }: { edge: Edge; onSaved: () => void }) {
  const saved = useMemo(() => valuesOf(edge.values), [edge])
  const http = edge.values.http_port ?? 80
  // a typed entry that can't join its list holds the save back; the list itself shows why
  const [drafts, setDrafts] = useState<Partial<Record<Key, string | null>>>({})
  const [round, setRound] = useState(0) // Discard starts the lists anew, so a typed entry goes too
  const draft = (key: Key) => (problem: string | null) => setDrafts((d) => ({ ...d, [key]: problem }))

  const form = useSettingsForm<Values>({
    saved,
    onSaved,
    defaults: { traefik_dashboard: false, raw_tcp: false, https_port: '443', lan_domain: '' },
    validate: (v) => {
      const port = portOf(v.https_port)
      const points = entryPointProblem(v.tcp_entrypoints, { http, https: v.https_port })
      return {
        ...Object.fromEntries(Object.entries(drafts).filter(([, problem]) => problem)),
        ...(saved.domain && !v.domain.trim() ? { domain: 'Enter a domain such as example.com.' } : {}),
        ...(!v.panel_host.trim() ? { panel_host: 'Enter a host name such as panel.' } : {}),
        ...(port === null ? { https_port: 'Enter a port from 1 to 65535.' } : port === http ? { https_port: `Port ${http} is the HTTP port.` } : {}),
        ...(points ? { tcp_entrypoints: points } : {}),
      }
    },
    // one call for the whole page: the settings depend on each other, and Traefik restarts once and not per setting
    sections: [{
      id: 'edge-settings', label: 'Domain', keys: KEYS,
      consequence: (changed) => consequence(changed) || undefined,
      save: async (v, changed) => {
        if (changed.includes('https_port')) await requireFreePort(Number(v.https_port))
        const r = await api<Edge | undefined>('/api/settings/edge', {
          method: 'PUT', body: Object.fromEntries(changed.map((k) => [k, wire(v, k)])),
        })
        return r?.values ? valuesOf({ ...edge.values, ...r.values }) : undefined
      },
    }],
  })
  const discard = () => { form.discard(); setDrafts({}); setRound((n) => n + 1) }
  const v = form.values
  const why = edge.read_only_reasons ?? {}
  const locked = (key: Key) => (edge.read_only ?? []).includes(key)
  const row = (key: Key, help?: string) => ({ ...form.row(key), locked: locked(key), help: locked(key) ? why[key] ?? 'This setting cannot change now.' : help })
  const domain = v.domain.trim().toLowerCase()
  const section = form.section('edge-settings')

  return (
    <>
      <SettingsForm form={{ ...form, discard }} label="Domain settings">
        <div className="stack" id={section.id}>
          {section.error && <p role="alert">{section.error}</p>}
          <Panel title="Domain" id="domain-address"
            description={<><Link to="/settings/certificates">Certificates</Link> and <Link to="/settings/remote-access">Remote access</Link> have their own pages.</>}>
            <SettingRow label="Domain" id="domain" {...row('domain', 'The domain you own. Every app gets a name under it.')}>
              <Input value={v.domain} placeholder="example.com" autoComplete="off" spellCheck={false} disabled={locked('domain')}
                onChange={(e) => form.set('domain', e.target.value)} />
            </SettingRow>
            <SettingRow label="Panel host" id="panel-host"
              {...row('panel_host', `Panel address: https://${v.panel_host.trim() || edge.values.panel_host}.${domain || 'example.com'}`)}>
              <Input value={v.panel_host} autoComplete="off" spellCheck={false} disabled={locked('panel_host')}
                onChange={(e) => form.set('panel_host', e.target.value)} />
            </SettingRow>
          </Panel>
          <Panel title="Panel behind another proxy" description="Only when a reverse proxy on another machine forwards to this panel.">
            <EntryList key={`proxies-${round}`} label="Panel proxies" id="panel-proxies" noun="panel proxy" placeholder="192.168.1.20" values={v.panel_proxies}
              check={checkUnicastV4} {...row('panel_proxies')} onChange={(x) => form.set('panel_proxies', x)} onProblem={draft('panel_proxies')}
              help={locked('panel_proxies') ? why.panel_proxies : "Addresses of the proxies that forward this panel from another machine's edge. List the address shown in the doctor warning or in the panel's 'bridge request refused … from <address>' log line. Only add addresses you control."} />
            <EntryList key={`hosts-${round}`} label="Panel hosts" id="panel-hosts" noun="panel host" placeholder="panel.example.com" values={v.panel_hosts}
              check={checkHost} {...row('panel_hosts')} onChange={(x) => form.set('panel_hosts', x)} onProblem={draft('panel_hosts')}
              help={locked('panel_hosts') ? why.panel_hosts : 'Extra fully qualified host names the panel answers on when a reverse proxy forwards them. Pair each with the proxy address in Panel proxies.'} />
          </Panel>
          <Panel title="Traefik" description={<>To publish another web service on your domain, use <Link to="/settings/external-routes">External routes</Link>.</>}>
            <SettingRow label="Traefik dashboard" id="traefik-dashboard" {...row('traefik_dashboard', domain
              ? `Read-only view of Traefik's routers, services and middlewares on https://traefik.${domain}, behind the panel sign-in. It shows every route's backend address. Turning it on or off restarts Traefik once.`
              : 'Needs a domain: set one above first.')}>
              <Toggle checked={v.traefik_dashboard} disabled={(!domain && !v.traefik_dashboard) || locked('traefik_dashboard')}
                onChange={(e) => form.set('traefik_dashboard', e.target.checked)} />
            </SettingRow>
            <SettingRow label="Raw TCP routes" id="raw-tcp" {...row('raw_tcp', domain
              ? "Serves an app's own TCP port through Traefik. There is no StackHull sign-in on it: the app's own login is the only gate. Forward those ports at your router. Turning it on or off restarts Traefik once."
              : 'Needs a domain: set one above first.')}>
              <Toggle checked={v.raw_tcp} disabled={(!domain && !v.raw_tcp) || locked('raw_tcp')}
                onChange={(e) => form.set('raw_tcp', e.target.checked)} />
            </SettingRow>
            <Disclosure title="More about raw TCP routes">
              <p>
                StackHull does not terminate TLS on such a route, and every client looks like the Traefik container to the
                app. Each app keeps its own port, beside the web routes. Apps are not redeployed when you change this.
              </p>
            </Disclosure>
            <Disclosure title="Advanced" summary="HTTPS port, LAN domain and the ports for mail and other TCP services">
              <SettingRow label="HTTPS port" id="https-port"
                {...row('https_port', 'Changes the address of the panel and of every app. The forward on your router must follow, or the panel cannot be reached from outside. The port is checked first; Traefik restarts.')}>
                <Input value={v.https_port} inputMode="numeric" autoComplete="off" disabled={locked('https_port')}
                  onChange={(e) => form.set('https_port', e.target.value)} />
              </SettingRow>
              <SettingRow label="LAN domain" id="lan-domain"
                {...row('lan_domain', 'The name the dashboard uses in links to apps on your LAN. It changes no route and no DNS record.')}>
                <Input value={v.lan_domain} placeholder="home.example.com" autoComplete="off" spellCheck={false} disabled={locked('lan_domain')}
                  onChange={(e) => form.set('lan_domain', e.target.value)} />
              </SettingRow>
              <EntryPoints rows={v.tcp_entrypoints} {...row('tcp_entrypoints')} help={locked('tcp_entrypoints') ? why.tcp_entrypoints : undefined}
                onChange={(x) => form.set('tcp_entrypoints', x)} />
            </Disclosure>
          </Panel>
        </div>
      </SettingsForm>
      <DnsRecords host={saved.panel_host} domain={saved.domain} dirty={form.dirty} />
    </>
  )
}

/** A taken port would leave the panel without an address, so the change is refused before it is sent. */
async function requireFreePort(port: number) {
  const { conflicts } = await api<Schemas['PortCheckOut']>('/api/network/ports/check', { method: 'POST', body: { port, proto: 'tcp', family: 'both' } })
  if (conflicts.length === 0) return
  const message = `Port ${port} is in use: ${conflicts.join('; ')}`
  throw new ApiError(422, 'port_in_use', message, { errors: [{ loc: ['body', 'https_port'], msg: message, type: 'port_in_use' }] })
}

function EntryPoints({ rows, help, error, changed, locked, onChange }: {
  rows: EntryPoint[]
  help?: string
  error?: string
  changed?: boolean
  locked: boolean
  onChange: (rows: EntryPoint[]) => void
}) {
  const edit = (i: number, part: Partial<EntryPoint>) => onChange(rows.map((r, n) => n === i ? { ...r, ...part } : r))
  return (
    <SettingRow label="TCP entry points" id="tcp-entry-points" group wide error={error} changed={changed} locked={locked}
      help={help ?? 'Extra ports Traefik listens on, used by mail and other TCP apps. Each needs a forward on your router. Removing one a mail app uses stops its mail port.'}>
      <div className="stack">
        <ul className="compact-rows" aria-label="TCP entry points">
          {rows.length === 0 && <li className="muted">No entry point is set.</li>}
          {rows.map((r, i) => (
            <li key={i}>
              <Input aria-label={`Name of entry point ${i + 1}`} value={r.name} placeholder="smtp" disabled={locked} autoComplete="off" spellCheck={false}
                onChange={(e) => edit(i, { name: e.target.value })} />
              <Input aria-label={`Port of entry point ${i + 1}`} value={r.port} placeholder="25" inputMode="numeric" disabled={locked} autoComplete="off"
                onChange={(e) => edit(i, { port: e.target.value })} />
              <Button size="sm" variant="ghost" aria-label={`Remove entry point ${r.name || i + 1}`} disabled={locked}
                onClick={(e) => {
                  // the rows have no key of their own: the last one's button goes, any other becomes the next row's
                  if (i === rows.length - 1) focusAfterRemove(e.currentTarget, document.getElementById('add-entry-point'))
                  onChange(rows.filter((_, n) => n !== i))
                }}>Remove</Button>
            </li>
          ))}
        </ul>
        <div className="actions"><Button id="add-entry-point" size="sm" disabled={locked} onClick={() => onChange([...rows, { name: '', port: '' }])}>Add entry point</Button></div>
      </div>
    </SettingRow>
  )
}

const TONE: Record<string, Tone> = { ok: 'ok', info: 'info', warn: 'warn', fail: 'fail' }

/** The records a person has to make without DNS mode Auto, and the check of what is live. Both use the saved domain. */
function DnsRecords({ host, domain, dirty }: { host: string; domain: string; dirty: boolean }) {
  const [results, setResults] = useState<Schemas['CheckOut'][]>([])
  const { error, pending, run } = useAction()
  const panel = `${host}.${domain}`
  return (
    <Panel title="DNS records" id="dns-records" actions={
      <Button busy={pending} disabled={!domain || dirty} onClick={() => void run(async () => setResults(await runDnsChecks()))}>Check DNS</Button>
    }>
      {!domain && <p className="muted">Set and save a domain first.</p>}
      {domain && dirty && <p className="muted">Save your changes first: the check uses the saved domain.</p>}
      {domain && (
        <div aria-label="DNS records to create" role="group">
          <p>Create these at your DNS provider, unproxied (&quot;DNS only&quot;), unless DNS mode Auto writes them for you:</p>
          <ul className="compact-rows">
            <li><code>{`${panel}  A  your public IPv4`}</code></li>
            <li><code>{`${panel}  AAAA  your global IPv6`}</code></li>
          </ul>
          <Disclosure title="More about these records">
            <p>
              With DNS mode Auto and a stored Cloudflare token, StackHull writes an explicit A and AAAA record for every host
              (the panel, each app host and each route host), with no zone-wide wildcard. The panel does not look up your
              addresses, so use your public IPv4 and your global IPv6.
            </p>
            <p>
              {`Each app host and route host gets its own A + AAAA pair. AdGuard DoT/DoQ client names need *.<adguard host>.${domain} (Cloudflare DNS-01 only). A name with only an AAAA record is unreachable from an IPv4-only client.`}
            </p>
          </Disclosure>
        </div>
      )}
      {error && <p role="alert">{error}</p>}
      <ul className="check-rows" aria-label="DNS checks">
        {results.map((c) => (
          <li key={c.id} data-status={c.status}>
            <StatusDot tone={TONE[c.status] ?? 'info'} />
            <span>{`${c.id}: ${c.status}, ${c.summary}`}{c.hint && ` (${c.hint})`}</span>
          </li>
        ))}
      </ul>
    </Panel>
  )
}
