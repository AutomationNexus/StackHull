import { useMemo } from 'react'
import { api, type Schemas } from '../../api/client'
import { useApi } from '../../api/useApi'
import { useSettingsForm } from '../../hooks/useSettingsForm'
import { Disclosure } from '../ui/Disclosure'
import { Input, Select, Toggle } from '../ui/Field'
import { Panel } from '../ui/Panel'
import { SettingsForm } from '../ui/SaveBar'
import { SettingRow } from '../ui/SettingRow'

type Settings = Schemas['DnsSettings']

interface Values {
  lan_rewrites: boolean
  ttl: string
  report_address: string
  mta_sts_mode: NonNullable<Settings['mta_sts_mode']>
  caa: boolean
  tlsa: boolean
  write_cap: string
}

const DEFAULTS: Values = { lan_rewrites: false, ttl: '300', report_address: '', mta_sts_mode: 'testing', caa: true, tlsa: false, write_cap: '20' }

const valuesOf = (s: Partial<Settings>): Values => ({
  lan_rewrites: s.lan_rewrites ?? DEFAULTS.lan_rewrites,
  ttl: String(s.ttl ?? DEFAULTS.ttl),
  report_address: s.report_address ?? '',
  mta_sts_mode: s.mta_sts_mode ?? DEFAULTS.mta_sts_mode,
  caa: s.caa ?? DEFAULTS.caa,
  tlsa: s.tlsa ?? DEFAULTS.tlsa,
  write_cap: String(s.write_cap ?? DEFAULTS.write_cap),
})

const whole = (text: string, min: number, max: number) => /^\d+$/.test(text.trim()) && Number(text) >= min && Number(text) <= max

function validate(v: Values): Partial<Record<keyof Values, string>> {
  return {
    ...(!whole(v.ttl, 60, 86400) && { ttl: 'Enter a whole number from 60 to 86400.' }),
    ...(!whole(v.write_cap, 1, 200) && { write_cap: 'Enter a whole number from 1 to 200.' }),
  }
}

/** One value as the API wants it. */
const toApi = (v: Values, key: keyof Values) =>
  key === 'ttl' || key === 'write_cap' ? Number(v[key]) : key === 'report_address' ? v[key].trim() || null : v[key]

/** The settings behind the records. The mode is not here: it switches at once in its own panel, and Auto asks first. */
export function DnsSettings() {
  const settings = useApi<Settings>('/api/settings/dns')
  if (!settings.data) {
    return (
      <Panel title="Record settings" loading={!settings.error}>
        {settings.error && <p role="alert">{settings.error}</p>}
      </Panel>
    )
  }
  return <DnsForm settings={settings.data} onSaved={settings.reload} />
}

function DnsForm({ settings, onSaved }: { settings: Settings; onSaved: () => void }) {
  const saved = useMemo(() => valuesOf(settings), [settings])
  const form = useSettingsForm<Values>({
    saved,
    onSaved,
    defaults: DEFAULTS,
    validate,
    sections: [{
      id: 'dns-settings', label: 'Record settings',
      keys: ['lan_rewrites', 'ttl', 'report_address', 'mta_sts_mode', 'caa', 'tlsa', 'write_cap'],
      consequence: 'Used at the next DNS run.',
      // Only what changed is sent, so a mode picked meanwhile is never written back.
      save: async (v, changed) => {
        await api('/api/settings/dns', { method: 'PUT', body: Object.fromEntries(changed.map((k) => [k, toApi(v, k)])) })
      },
    }],
  })
  const v = form.values
  return (
    <SettingsForm form={form} label="DNS settings">
      <Panel title="Record settings" {...form.section('dns-settings')}>
        <SettingRow label="LAN rewrites" id="lan-rewrites" {...form.row('lan_rewrites')}
          help={<>AdGuard answers LAN clients with this host&apos;s LAN address. Only clients in the host&apos;s LAN subnet get
            it; remote AdGuard clients (DoT, DoQ, DoH) keep the public answers.</>}>
          <Toggle checked={v.lan_rewrites} onChange={(e) => form.set('lan_rewrites', e.target.checked)} />
        </SettingRow>
        <Disclosure title="Advanced" summary="Lifetime of records, mail reports, CAA and TLSA records, write limit" id="dns-advanced">
          <SettingRow label="Record lifetime (TTL)" id="dns-ttl" {...form.row('ttl')}
            help="Seconds that other servers may keep a record, 60 to 86400. A short time makes an address change visible sooner.">
            <Input inputMode="numeric" value={v.ttl} onChange={(e) => form.set('ttl', e.target.value)} />
          </SettingRow>
          <SettingRow label="Mail report address" id="dns-report" {...form.row('report_address')}
            help="Other mail servers send their DMARC and TLS reports here. It goes into public DNS records, so anyone can read it. Empty: postmaster at your domain.">
            <Input type="email" value={v.report_address} placeholder="postmaster@example.com" onChange={(e) => form.set('report_address', e.target.value)} />
          </SettingRow>
          <SettingRow label="Mail encryption policy (MTA-STS)" id="dns-mta-sts" {...form.row('mta_sts_mode')}
            help="Testing only reports problems. Enforce makes other servers refuse to deliver without valid encryption, so use it when the reports are clean. A change redeploys Stalwart while DNS is on.">
            <Select value={v.mta_sts_mode} onChange={(e) => form.set('mta_sts_mode', e.target.value as Values['mta_sts_mode'])}
              options={[{ value: 'testing', label: 'Testing' }, { value: 'enforce', label: 'Enforce' }]} />
          </SettingRow>
          <SettingRow label="CAA records" id="dns-caa" {...form.row('caa')} help="Say in DNS that only Let's Encrypt may issue certificates for your domain. Any other issuer is then refused.">
            <Toggle checked={v.caa} onChange={(e) => form.set('caa', e.target.checked)} />
          </SettingRow>
          <SettingRow label="TLSA records" id="dns-tlsa" {...form.row('tlsa')}
            help="Publish the fingerprint of the mail certificate (DANE). Published only while DNSSEC is active for the domain. A wrong fingerprint makes strict mail servers refuse to deliver, and turning DNSSEC off leaves the records published.">
            <Toggle checked={v.tlsa} onChange={(e) => form.set('tlsa', e.target.checked)} />
          </SettingRow>
          <SettingRow label="Most changes in one run" id="dns-write-cap" {...form.row('write_cap')}
            help="A run that would write more records than this stops, so a mistake can't rewrite the whole zone. 1 to 200.">
            <Input inputMode="numeric" value={v.write_cap} onChange={(e) => form.set('write_cap', e.target.value)} />
          </SettingRow>
        </Disclosure>
      </Panel>
    </SettingsForm>
  )
}
