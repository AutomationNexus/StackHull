import { useMemo, useState } from 'react'
import { api, post, type Schemas } from '../../api/client'
import { useAction } from '../../api/useAction'
import { useApi } from '../../api/useApi'
import { ExtraNetworks } from '../../components/network/ExtraNetworks'
import { GatewayRow } from '../../components/network/GatewayRow'
import { NetGrants } from '../../components/network/NetGrants'
import { PortCheck } from '../../components/network/PortCheck'
import { probeTargetProblem } from '../../components/network/probeTarget'
import { StatusDot, type Tone } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { Disclosure } from '../../components/ui/Disclosure'
import { Input, Select } from '../../components/ui/Field'
import { LockedValue } from '../../components/ui/LockedValue'
import { PageHeader } from '../../components/ui/PageHeader'
import { Panel } from '../../components/ui/Panel'
import { SettingsForm } from '../../components/ui/SaveBar'
import { SettingRow } from '../../components/ui/SettingRow'
import { Table } from '../../components/ui/Table'
import { useSettingsForm } from '../../hooks/useSettingsForm'

type Net = Schemas['NetworkSettingsResponse']
type Mode = Net['values']['v6_mode']

/** Networks & ports: the default network with the page's save bar, then what is in use, extra networks and the checks. */
export function Network() {
  const net = useApi<Net>('/api/settings/network')
  const addresses = useApi<Schemas['AddressList']>('/api/network/addresses')
  const ports = useApi<Schemas['PortList']>('/api/network/ports')
  return (
    <div className="stack settings-network">
      <PageHeader title="Networks & ports" summary="The panel's Docker network, the addresses and ports the apps use, and extra networks." />
      {net.error && <p role="alert">{net.error}</p>}
      {net.data ? <Basics net={net.data} onSaved={net.reload} /> : !net.error && <Panel title="Default network" loading>{null}</Panel>}
      <ExtraNetworks />
      <Panel title="Static addresses" id="static-addresses" description="Apps with a fixed address. Set one in the app's own settings."
        loading={!addresses.data && !addresses.error}>
        {addresses.error && <p role="alert">{addresses.error}</p>}
        {addresses.data && (
          <Table label="Static addresses" empty="No app has a fixed address." rows={addresses.data.addresses}
            rowKey={(a) => `${a.app_id}${a.container}${a.network}${a.family}`}
            columns={[
              { key: 'app_id', label: 'App', render: (a) => `${a.app_id} / ${a.container}` },
              { key: 'address', label: 'Address', render: (a) => <code>{a.address}</code> },
              { key: 'network', label: 'Network' },
              { key: 'family', label: 'IP version', render: (a) => family(a.family) },
            ]} />
        )}
      </Panel>
      <Panel title="Host ports" id="host-ports" description="Ports of this host that apps have open." loading={!ports.data && !ports.error}>
        {ports.error && <p role="alert">{ports.error}</p>}
        {ports.data && (
          <Table label="Host ports" empty="No app has a port open on this host." rows={ports.data.ports}
            rowKey={(p) => `${p.app_id}${p.container}${p.container_port}${p.proto}${p.family}`}
            columns={[
              { key: 'app_id', label: 'App', render: (p) => `${p.app_id} / ${p.container}` },
              { key: 'host_port', label: 'Host port', render: (p) => <code>{`${p.host_ip}:${p.host_port}/${p.proto}`}</code> },
              { key: 'container_port', label: 'Goes to', render: (p) => <code>{p.container_port}</code> },
              { key: 'family', label: 'IP version', render: (p) => family(p.family) },
            ]} />
        )}
        <PortCheck />
      </Panel>
      <NetGrants />
      <Preflight />
    </div>
  )
}

const family = (f: string) => f === 'both' ? 'IPv4 and IPv6' : f === 'v4' ? 'IPv4' : 'IPv6'

const MODES: { value: Mode; label: string }[] = [
  { value: 'nat66', label: 'NAT66 (nat66)' }, { value: 'ula', label: 'Private addresses only (ula)' },
  { value: 'off', label: 'Off (off)' }, { value: 'routed', label: 'Routed prefix (routed)' },
]
/** What a publish address does not do (docs/networking.md, "The publish address"): saving it rewrites no stored bind. */
const PUBLISH_SCOPE = 'Each app moves to it at its next redeploy. Ports that need a router forward, and the edge on 80 and 443, stay on every address.'

const TEXT = ['name', 'v4_subnet', 'v4_gateway', 'v6_subnet', 'v6_gateway', 'v6_mode', 'publish_ip_v4', 'publish_ip_v6', 'ula_pool', 'probe_target'] as const
type Values = Record<(typeof TEXT)[number] | 'ipam_exclude', string>

const valuesOf = (v: Net['values']): Values => ({
  ...Object.fromEntries(TEXT.map((k) => [k, v[k] ?? ''])) as Record<(typeof TEXT)[number], string>,
  ipam_exclude: (v.ipam_exclude ?? []).join('\n'),
})
const lines = (text: string) => text.split('\n').map((l) => l.trim()).filter(Boolean)

function Basics({ net, onSaved }: { net: Net; onSaved: () => void }) {
  const why = net.read_only_reasons
  const saved = useMemo(() => valuesOf(net.values), [net])
  const form = useSettingsForm<Values>({
    saved,
    onSaved,
    // a stored value from before the server checked it may stay as it is
    validate: (v) => {
      const probe = v.probe_target === saved.probe_target ? undefined : probeTargetProblem(v.probe_target)
      return probe ? { probe_target: probe } : {}
    },
    defaults: { publish_ip_v4: '', publish_ip_v6: '', ipam_exclude: '', probe_target: '' },
    sections: [{
      id: 'default-network', label: 'Default network', keys: [...TEXT, 'ipam_exclude'],
      consequence: (changed) => changed.some((k) => k.startsWith('publish_ip')) ? 'Each app moves to the new address at its next redeploy.' : undefined,
      save: async (v, changed) => {
        const body = Object.fromEntries(changed.filter((k) => !net.read_only.includes(k))
          .map((k) => [k, k === 'ipam_exclude' ? lines(v[k]) : v[k].trim() || null]))
        if (Object.keys(body).length) await api('/api/settings/network', { method: 'PUT', body })
      },
    }],
  })
  const text = (key: (typeof TEXT)[number], label: string, id: string, help?: string, placeholder?: string) => {
    const locked = key in why
    return (
      <SettingRow label={label} id={id} locked={locked} help={why[key] ?? help} {...form.row(key)}>
        <Input value={form.values[key]} disabled={locked} placeholder={placeholder} onChange={(e) => form.set(key, e.target.value)} />
      </SettingRow>
    )
  }
  const gateway = (key: 'v4_gateway' | 'v6_gateway', label: string, id: string) => (
    <GatewayRow label={label} id={id} reason={why[key]} value={form.values[key]} onChange={(x) => form.set(key, x)} {...form.row(key)} />
  )
  const exclude = form.row('ipam_exclude')
  return (
    <SettingsForm form={form} label="Network settings">
      <Panel title="Default network" description="Every app joins this network. Its name and ranges are fixed once it exists." {...form.section('default-network')}>
        {text('name', 'Network name', 'network-name')}
        {text('v4_subnet', 'IPv4 subnet', 'ipv4-subnet')}
        {gateway('v4_gateway', 'IPv4 gateway', 'ipv4-gateway')}
        {text('v6_subnet', 'IPv6 subnet', 'ipv6-subnet')}
        {gateway('v6_gateway', 'IPv6 gateway', 'ipv6-gateway')}
        <SettingRow label="IPv6 mode" id="ipv6-mode" locked={'v6_mode' in why} help={why.v6_mode} {...form.row('v6_mode')}>
          <Select value={form.values.v6_mode} options={MODES} disabled={'v6_mode' in why} onChange={(e) => form.set('v6_mode', e.target.value)} />
        </SettingRow>
        {text('publish_ip_v4', 'IPv4 publish address', 'ipv4-publish-address',
          `The host address LAN and Domain ports bind to. Empty binds every address. ${PUBLISH_SCOPE}`, 'Every address')}
        {text('publish_ip_v6', 'IPv6 publish address', 'ipv6-publish-address',
          `The host address LAN and Domain ports bind to over IPv6. Empty binds every address; a set address needs an IPv6 mode other than off. ${PUBLISH_SCOPE}`, 'Every address')}
        <SettingRow label="Keep StackHull off these ranges" id="excluded-ranges" wide {...exclude}
          help="One CIDR per line, for a remote LAN the host has no route to. New networks never pick inside them.">
          <textarea id="excluded-ranges" rows={3} value={form.values.ipam_exclude} onChange={(e) => form.set('ipam_exclude', e.target.value)}
            aria-invalid={exclude.error ? true : undefined}
            aria-describedby={exclude.error ? 'excluded-ranges-help excluded-ranges-error' : 'excluded-ranges-help'} />
        </SettingRow>
        <SettingRow label="Trusted proxy ranges" id="trusted-proxy-ranges" group locked help={why.trusted_proxy_cidrs}>
          <LockedValue>{net.values.trusted_proxy_cidrs.join(', ') || 'None'}</LockedValue>
        </SettingRow>
        <Disclosure title="Advanced" summary="The private IPv6 pool and the target of the IPv6 test">
          {text('ula_pool', 'Private IPv6 pool', 'ula-pool',
            'A /48 inside fd00::/8 that new networks take their private IPv6 ranges from. Networks that exist keep theirs.')}
          {text('probe_target', 'IPv6 test target', 'probe-target',
            'A host and port the IPv6 test connects to, like example.com:443. The host needs an IPv6 address. Empty uses the built-in target.', 'Built-in target')}
        </Disclosure>
      </Panel>
    </SettingsForm>
  )
}

const TONE: Record<string, Tone> = { ok: 'ok', info: 'info', warn: 'warn', fail: 'fail' }

/** The doctor's network checks (the wizard's setup preflight only works before the network exists). */
function Preflight() {
  const [checks, setChecks] = useState<Schemas['CheckOut'][] | null>(null)
  const { error, pending, run } = useAction()
  return (
    <Panel title="Network checks" id="network-checks" description="Tests the network, the addresses and the ports of this host. Changes nothing." actions={
      <Button busy={pending} onClick={() => void run(async () => setChecks((await post<Schemas['Doctor']>('/api/system/doctor')).checks.filter((c) => c.id.startsWith('net.'))))}>
        Run network checks
      </Button>
    }>
      {error && <p role="alert">{error}</p>}
      {!checks && !error && <p className="muted">Not run yet.</p>}
      <ul className="check-rows" aria-label="Network checks">
        {checks?.map((c) => (
          <li key={c.id} data-status={c.status}>
            <StatusDot tone={TONE[c.status] ?? 'info'} />
            <span>{`${c.id}: ${c.status}, ${c.summary}`}{c.hint && <span className="muted">{` (${c.hint})`}</span>}</span>
          </li>
        ))}
      </ul>
    </Panel>
  )
}
