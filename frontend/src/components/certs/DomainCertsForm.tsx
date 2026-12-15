import { useRef, useState, type ReactNode } from 'react'
import { api, ApiError, post, type Schemas } from '../../api/client'
import { useApi } from '../../api/useApi'

type Edge = Schemas['EdgeSettingsResponse']
type CertsCfg = Schemas['CertsSettingsResponse']
type Challenge = NonNullable<Schemas['CertsSettings']['challenge']>
type CheckRow = Schemas['CheckOut']

/** The live DNSSEC and DANE answer as check rows: a missing registrar DS and an unserved pin show here. */
function verifyRows(v: Schemas['DnsVerify']): CheckRow[] {
  const dnssec: Record<Schemas['DnsVerify']['dnssec'], Pick<CheckRow, 'status' | 'summary' | 'hint'>> = {
    secure: { status: 'ok', summary: 'DNSSEC validates on a public resolver (live)', hint: null },
    unsigned: { status: 'warn', summary: 'DNSSEC is not active: the zone is unsigned', hint: 'enable DNSSEC in Cloudflare' },
    'ds-missing': {
      status: 'fail',
      summary: 'the zone is signed but DNSSEC does not validate: the registrar DS record is missing or stale',
      hint: 'check the DS record at your registrar',
    },
    bogus: {
      status: 'fail',
      summary: 'a validating resolver rejects the zone (bogus)',
      hint: "check the DS record and the zone's DNSKEYs",
    },
    unknown: { status: 'warn', summary: 'could not reach a public validating resolver', hint: null },
  }
  const rows: CheckRow[] = [{ id: 'dnssec', data: {}, ...dnssec[v.dnssec] }]
  const inUse = v.tlsa_records > 0 || v.current_pin_live === false || v.next_pin_live != null
  if (!inUse) return rows // no mail TLSA set is published yet: nothing to verify
  if (v.current_pin_live === false) {
    rows.push({ id: 'dns.tlsa', status: 'fail', data: {}, hint: 'publish the pin (hull dns apply) or roll the mail certificate back',
                summary: 'no published TLSA pin matches the served mail key: DANE senders refuse mail' })
  } else if (v.tlsa === 'unvalidated' || v.tlsa === 'bogus') {
    rows.push({ id: 'dns.tlsa', status: v.tlsa === 'bogus' ? 'fail' : 'warn', data: {},
                summary: 'the TLSA records are served but DNSSEC does not validate them', hint: null })
  } else if (v.next_pin_live === false) {
    rows.push({ id: 'dns.tlsa', status: 'warn', data: {}, hint: 'run hull dns apply (publish the next pin)',
                summary: 'the next rotation pin is not published: the next mail certificate renewal will hold' })
  } else {
    rows.push({ id: 'dns.tlsa', status: 'ok', data: {}, hint: null,
                summary: 'the published TLSA pins match the served mail key and the next key' })
  }
  return rows
}

export interface SavedDomain {
  domain: string
  panelHost: string
  challenge: Challenge
  staging: boolean
}

interface Props {
  submitLabel: string
  /** Called after every setting (and a typed token) is saved. */
  onSaved: (saved: SavedDomain) => void
  /** Extra buttons next to the submit button (Back, ...). */
  actions?: ReactNode
  busy?: boolean
}

/** Loads the saved settings, then renders the form; shared by the wizard step and Settings. */
export function DomainCertsForm(props: Props) {
  const edge = useApi<Edge>('/api/settings/edge')
  const certs = useApi<CertsCfg>('/api/settings/certs')
  const status = useApi<Schemas['StatusOut']>('/api/certs/status')
  const error = edge.error ?? certs.error ?? status.error
  if (error) return <p role="alert">{error}</p>
  if (!edge.data || !certs.data || !status.data) return <p>Loading...</p>
  return <Fields {...props} edge={edge.data.values} certs={certs.data.values} stored={status.data.cloudflare_set} />
}

function Fields({ edge, certs, stored, submitLabel, onSaved, actions, busy }: Props & {
  edge: Edge['values']
  certs: CertsCfg['values']
  stored: boolean
}) {
  const [domain, setDomain] = useState(edge.domain ?? '')
  const [host, setHost] = useState(edge.panel_host)
  const [challenge, setChallenge] = useState<Challenge>(certs.challenge ?? 'http01')
  const [email, setEmail] = useState(certs.email ?? '')
  const [staging, setStaging] = useState(certs.staging)
  const [wildcard, setWildcard] = useState(certs.wildcard)
  const [tokenSet, setTokenSet] = useState(stored)
  const [results, setResults] = useState<Schemas['CheckOut'][]>([])
  const [error, setError] = useState<string | null>(null)
  const [working, setWorking] = useState(false)
  // write-only: read from the input at save time and cleared right after, never held in state
  const token = useRef<HTMLInputElement>(null)
  const dns = challenge === 'dns01_cloudflare'

  async function save(): Promise<SavedDomain> {
    const d = domain.trim().toLowerCase()
    await api('/api/settings/edge', { method: 'PUT', body: { domain: d, panel_host: host.trim() } })
    await api('/api/settings/certs', {
      method: 'PUT',
      body: { challenge, email: email.trim() || null, staging, wildcard: dns && wildcard },
    })
    const typed = (token.current?.value ?? '').trim()
    if (dns && typed) {
      await api('/api/certs/cloudflare-token', { method: 'PUT', body: { token: typed } })
      if (token.current) token.current.value = ''
      setTokenSet(true)
    }
    return { domain: d, panelHost: host.trim(), challenge, staging }
  }

  async function run(fn: () => Promise<void>) {
    setError(null)
    setWorking(true)
    try {
      await fn()
    } catch (e) {
      setError(e instanceof ApiError ? e.message : 'Request failed')
    } finally {
      setWorking(false)
    }
  }

  const checkDns = () =>
    run(async () => {
      await save()
      // The live DNSSEC/TLSA probe is advisory: if it fails, still show preflight.
      const [pre, v] = await Promise.all([
        post<Schemas['CheckOut'][]>('/api/certs/preflight'),
        api<Schemas['DnsVerify']>('/api/dns/verify').catch(() => null),
      ])
      setResults(v ? [...pre, ...verifyRows(v)] : pre)
    })

  return (
    <form onSubmit={(e) => { e.preventDefault(); void run(async () => onSaved(await save())) }}>
      <label>Domain<input value={domain} onChange={(e) => setDomain(e.target.value)} placeholder="example.com" required /></label>
      <label>Panel host<input value={host} onChange={(e) => setHost(e.target.value)} required /></label>
      <p className="muted">Panel address: {`https://${host || edge.panel_host}.${domain || 'example.com'}`}</p>
      <fieldset>
        <legend>Challenge</legend>
        <label>
          <input type="radio" name="challenge" checked={!dns} onChange={() => { setChallenge('http01'); setWildcard(false) }} />
          HTTP-01
        </label>
        <label>
          <input type="radio" name="challenge" checked={dns} onChange={() => setChallenge('dns01_cloudflare')} />
          Cloudflare DNS-01
        </label>
      </fieldset>
      {!dns && (
        <p className="muted">
          {`The internet's port 80 must reach this host's port ${edge.http_port} (forward it on your router if needed); DNS-01 needs no open port.`}
        </p>
      )}
      <label>Email<input type="email" value={email} onChange={(e) => setEmail(e.target.value)} /></label>
      <label>
        <input type="checkbox" checked={staging} onChange={(e) => setStaging(e.target.checked)} />
        Staging
      </label>
      <p className="muted">Use staging until the setup works; production has rate limits.</p>
      <label>
        <input type="checkbox" checked={wildcard} disabled={!dns} onChange={(e) => setWildcard(e.target.checked)} />
        Wildcard (legacy shared certificate)
      </label>
      <p className="muted">
        Legacy only: with a domain set, StackHull issues one certificate per host; the wildcard applies only to the old shared certificate (DNS-01).
      </p>
      {dns && (
        <label>
          Cloudflare API token
          <input type="password" ref={token} autoComplete="off" placeholder={tokenSet ? 'stored' : ''} />
          {tokenSet && <span> (stored)</span>}
        </label>
      )}
      <button type="button" onClick={() => void checkDns()} disabled={!domain.trim() || working || busy}>Check DNS</button>
      {domain.trim() && (() => {
        const d = domain.trim().toLowerCase()
        const panel = `${host.trim() || edge.panel_host}.${d}`
        return (
          <div aria-label="DNS records to create">
            <p className="muted">
              With DNS mode Auto and a stored Cloudflare token, StackHull writes an explicit A and AAAA record for
              every host (the panel, each app host and each route host), with no zone-wide wildcard. To create the
              records at your DNS provider yourself, add these unproxied ("DNS only"). The panel does not look up
              your addresses, so use your public IPv4 and your global IPv6:
            </p>
            <ul>
              <li key={`${panel}-a`}>{`${panel}  A  your public IPv4`}</li>
              <li key={`${panel}-aaaa`}>{`${panel}  AAAA  your global IPv6`}</li>
            </ul>
            <p className="muted">
              {`Each app host and route host gets its own A + AAAA pair. AdGuard DoT/DoQ client names need *.<adguard host>.${d} (Cloudflare DNS-01 only). A name with only an AAAA record is unreachable from an IPv4-only client.`}
            </p>
          </div>
        )
      })()}
      <ul className="checks" aria-label="DNS checks">
        {results.map((c) => (
          <li key={c.id} data-status={c.status}>{`${c.id}: ${c.status}, ${c.summary}`}{c.hint && ` (${c.hint})`}</li>
        ))}
      </ul>
      {error && <p role="alert">{error}</p>}
      <div className="actions">
        {actions}
        <button type="submit" disabled={!domain.trim() || working || busy}>{submitLabel}</button>
      </div>
    </form>
  )
}
