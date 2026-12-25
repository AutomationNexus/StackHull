import { useMemo, useRef, useState } from 'react'
import { api, describeError, post, type Schemas } from '../../api/client'
import { useAction } from '../../api/useAction'
import { useApi } from '../../api/useApi'
import { AppCertsTable } from '../../components/certs/AppCertsTable'
import { CertAddForm } from '../../components/certs/CertAddForm'
import { CertRow } from '../../components/certs/CertRow'
import { JobView } from '../../components/JobView'
import { ReauthDialog } from '../../components/ReauthDialog'
import { Button } from '../../components/ui/Button'
import { ConfirmDialog } from '../../components/ui/ConfirmDialog'
import { ChoiceCards } from '../../components/ui/ChoiceCards'
import { EmptyState } from '../../components/ui/EmptyState'
import { Input, Toggle } from '../../components/ui/Field'
import { PageHeader } from '../../components/ui/PageHeader'
import { Panel } from '../../components/ui/Panel'
import { SettingsForm } from '../../components/ui/SaveBar'
import { SettingRow } from '../../components/ui/SettingRow'
import { useSettingsForm } from '../../hooks/useSettingsForm'

type Certs = Schemas['CertsSettingsResponse']
type Challenge = NonNullable<Schemas['CertsSettings']['challenge']>

/**
 * Certificates: how they are requested, the Cloudflare token, every certificate with its actions and which app uses
 * which. Every refusal is the server's own message; removal asks first, then for the password, and the list is then read again.
 */
export function Certificates() {
  const settings = useApi<Certs>('/api/settings/certs')
  const edge = useApi<Schemas['EdgeSettingsResponse']>('/api/settings/edge')
  const list = useApi<Schemas['CertOut'][]>('/api/certs')
  const status = useApi<Schemas['StatusOut']>('/api/certs/status')
  const assigned = useApi<Schemas['AssignmentOut'][]>('/api/certs/assignments')
  const [jobId, setJobId] = useState<number | null>(null)
  const [running, setRunning] = useState(false)
  const [note, setNote] = useState<string | null>(null)
  const [adding, setAdding] = useState(false)
  const [removing, setRemoving] = useState<{ name: string; sure: boolean } | null>(null)
  const [refused, setRefused] = useState<{ name: string; message: string } | null>(null)
  const { error, run } = useAction()

  const reload = () => {
    list.reload()
    status.reload()
    assigned.reload()
  }
  const start = (id: number) => { setJobId(id); setRunning(true) }
  const issue = () => run(async () => start((await post<Schemas['JobAccepted']>('/api/certs/issue')).job_id))
  const renew = (name: string) =>
    run(async () => {
      setNote(null)
      setRefused(null)
      const r = await post<Schemas['RenewOut']>(`/api/certs/${encodeURIComponent(name)}/renew`)
      if (r.job_id === null) setNote(r.message)
      else start(r.job_id)
    })

  async function remove(name: string) {
    setRefused(null)
    try {
      await api(`/api/certs/${encodeURIComponent(name)}`, { method: 'DELETE' })
    } catch (e) {
      setRefused({ name, message: describeError(e) })
    }
    reload()
  }

  const loadError = settings.error ?? edge.error
  return (
    <div className="stack certs">
      <PageHeader title="Certificates" summary="How the panel and the apps get their HTTPS certificates, and which app uses which."
        actions={<Button variant="primary" disabled={running} onClick={() => void issue()}>Issue now</Button>} />
      {error && <p role="alert">{error}</p>}
      {jobId !== null && <JobView key={jobId} jobId={jobId} onEnd={() => { setRunning(false); reload() }} />}
      {loadError && <p role="alert">{loadError}</p>}
      {status.error && <p role="alert">{status.error}</p>}
      {settings.data && edge.data
        ? <Issuing certs={settings.data} httpPort={edge.data.values.http_port ?? 80} tokenStored={status.data?.cloudflare_set}
            statusFailed={status.error !== undefined} onSaved={() => { settings.reload(); reload() }} />
        : !loadError && <Panel title="How certificates are requested" loading>{null}</Panel>}
      <Panel title="Certificates" id="certificates" loading={!list.data && !list.error}
        description="StackHull makes one for every host by itself. Add a named one only for a special case."
        actions={<Button onClick={() => setAdding(true)}>New certificate</Button>}>
        {list.error && <p role="alert">{list.error}</p>}
        {note && <p role="status">{note}</p>}
        {list.data?.length === 0 && <EmptyState title="No certificates yet" />}
        {!!list.data?.length && (
          <ul className="cert-list" aria-label="Certificates">
            {list.data.map((c) => (
              <CertRow key={c.name} cert={c} busy={running}
                check={status.data?.certs.find((s) => s.name === c.name)}
                error={refused?.name === c.name ? refused.message : null}
                onRenew={(n) => void renew(n)} onRemove={(name) => setRemoving({ name, sure: false })} />
            ))}
          </ul>
        )}
      </Panel>
      <Panel title="App certificates" id="app-certificates" loading={!assigned.data && !assigned.error}>
        {assigned.error && <p role="alert">{assigned.error}</p>}
        <AppCertsTable rows={assigned.data ?? []} certs={list.data?.map((c) => c.name) ?? []} onChanged={reload} />
      </Panel>
      {adding && <CertAddForm onAdded={reload} onClose={() => setAdding(false)} />}
      {removing && !removing.sure && (
        <ConfirmDialog title={`Remove the certificate ${removing.name}?`} confirmLabel="Remove certificate"
          onConfirm={() => setRemoving({ ...removing, sure: true })} onCancel={() => setRemoving(null)}>
          The certificate and its private key are deleted from this host and it is no longer renewed. To have it again,
          you add it again and a new one is requested. One that an app still uses is not removed.
        </ConfirmDialog>
      )}
      {removing?.sure && (
        <ReauthDialog
          onDone={(ok) => {
            const { name } = removing
            setRemoving(null)
            if (ok) void remove(name)
          }}
        />
      )}
    </div>
  )
}

interface Values { challenge: Challenge; email: string; staging: boolean; wildcard: boolean }

function Issuing({ certs, httpPort, tokenStored, statusFailed, onSaved }: {
  certs: Certs
  httpPort: number
  /** Undefined while it is not known. */
  tokenStored?: boolean
  statusFailed: boolean
  onSaved: () => void
}) {
  const saved = useMemo<Values>(() => ({
    challenge: certs.values.challenge ?? 'http01', email: certs.values.email ?? '',
    staging: certs.values.staging, wildcard: certs.values.wildcard,
  }), [certs])
  const form = useSettingsForm<Values>({
    saved,
    onSaved,
    defaults: { staging: false, wildcard: false },
    sections: [{
      id: 'cert-settings', label: 'How certificates are requested', keys: ['challenge', 'email', 'staging', 'wildcard'],
      save: async (v) => {
        const wildcard = v.challenge === 'dns01_cloudflare' && v.wildcard
        await api('/api/settings/certs', { method: 'PUT', body: { challenge: v.challenge, email: v.email.trim() || null, staging: v.staging, wildcard } })
        return { wildcard }
      },
    }],
  })
  const v = form.values
  const dns = v.challenge === 'dns01_cloudflare'
  return (
    <>
      <SettingsForm form={form} label="Certificate settings">
        <Panel title="How certificates are requested" {...form.section('cert-settings')}>
          <SettingRow label="Challenge" id="challenge" group wide {...form.row('challenge')} help="How Let's Encrypt checks that the domain is yours.">
            <ChoiceCards value={v.challenge} onChange={(x) => form.set('challenge', x as Challenge)} options={[
              { value: 'http01', label: 'HTTP-01', help: `The internet's port 80 must reach this host's port ${httpPort} (forward it on your router if needed).` },
              { value: 'dns01_cloudflare', label: 'Cloudflare DNS-01', help: 'Needs no open port, but a Cloudflare API token.' },
            ]} />
          </SettingRow>
          <SettingRow label="Email" id="acme-email" {...form.row('email')} help="Let's Encrypt writes here when a certificate is about to end. Optional.">
            <Input type="email" value={v.email} placeholder="you@example.com" onChange={(e) => form.set('email', e.target.value)} />
          </SettingRow>
          <SettingRow label="Staging" id="staging" {...form.row('staging')}
            help="Browsers do not trust staging certificates. Use staging until the setup works; production has rate limits.">
            <Toggle checked={v.staging} onChange={(e) => form.set('staging', e.target.checked)} />
          </SettingRow>
          {dns && (
            <SettingRow label="Wildcard (legacy shared certificate)" id="wildcard" {...form.row('wildcard')}
              help="Legacy only: with a domain set, StackHull issues one certificate per host; the wildcard applies only to the old shared certificate.">
              <Toggle checked={v.wildcard} onChange={(e) => form.set('wildcard', e.target.checked)} />
            </SettingRow>
          )}
        </Panel>
      </SettingsForm>
      {(dns || tokenStored) && <TokenPanel stored={tokenStored} statusFailed={statusFailed} onSaved={onSaved} />}
    </>
  )
}

/** The token is write-only: read from the input when it is saved, cleared right after, and never held in state. */
function TokenPanel({ stored, statusFailed, onSaved }: { stored?: boolean; statusFailed: boolean; onSaved: () => void }) {
  const token = useRef<HTMLInputElement>(null)
  const [done, setDone] = useState(false)
  const [typed, setTyped] = useState(false)
  const { error, pending, run } = useAction()
  const help = stored || done ? 'A token is stored. It is never shown; a new one replaces it.'
    : stored === false ? 'No token is stored yet.'
      : statusFailed ? 'It is not known whether a token is stored: the check failed. A new one replaces it.'
        : 'Checking whether a token is stored.'
  const save = () => run(async () => {
    setDone(false)
    const value = (token.current?.value ?? '').trim()
    if (!value) return
    await api('/api/certs/cloudflare-token', { method: 'PUT', body: { token: value } })
    if (token.current) token.current.value = ''
    setTyped(false)
    setDone(true)
    onSaved()
  })
  return (
    <Panel title="Cloudflare" description="Used for the DNS-01 challenge and for the DNS records StackHull writes.">
      <form onSubmit={(e) => { e.preventDefault(); void save() }}>
        <SettingRow label="Cloudflare API token" id="cloudflare-token"
          help={help} error={error ?? undefined}>
          <Input type="password" ref={token} autoComplete="off" placeholder={stored || done ? 'stored' : ''}
            onChange={(e) => { setDone(false); setTyped(Boolean(e.target.value.trim())) }} />
          <Button type="submit" busy={pending} disabled={!typed}>Save token</Button>
        </SettingRow>
        {done && <p role="status">Token saved.</p>}
      </form>
    </Panel>
  )
}
