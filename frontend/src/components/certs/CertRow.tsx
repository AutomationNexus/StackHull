import { useState } from 'react'
import { api, ApiError, type Schemas } from '../../api/client'
import { Badge, type Tone } from '../ui/Badge'
import { Button } from '../ui/Button'

type Cert = Schemas['CertOut']
type Endpoint = Schemas['EndpointOut']

const TONE: Record<Cert['status'], Tone> = { active: 'ok', pending: 'info', failed: 'fail' }
const CHECK: Record<Endpoint['state'], string> = { ok: 'ok', mismatch: 'warn', unreachable: 'fail' }

/**
 * One certificate in the `Certificates` list: names, status, expiry, the last error, the daily
 * check's verdict, and Renew / Verify / Remove. Remove is never hidden for a named certificate,
 * not even for `default`: the server's refusal (a CONFLICT) is what the operator reads, shown here
 * as `error`. A per-host certificate (`kind === 'host'`) has no Remove button: it is managed
 * automatically from the edge's hosts.
 */
export function CertRow({ cert, check, busy, error, onRenew, onRemove }: {
  cert: Cert
  check?: Schemas['CertStatus']
  busy: boolean
  /** The last refused action on this certificate, in the server's words. */
  error?: string | null
  onRenew: (name: string) => void
  onRemove: (name: string) => void
}) {
  const [checks, setChecks] = useState<Endpoint[] | null>(null)
  const [verifyError, setVerifyError] = useState<string | null>(null)
  const [verifying, setVerifying] = useState(false)
  // a per-host certificate has no scope of its own: it follows the domain and challenge settings
  const scope = cert.kind !== 'host' && cert.base_domain ? `${cert.wildcard ? '*.' : ''}${cert.base_domain}` : null

  async function verify() {
    setVerifying(true)
    setVerifyError(null)
    try {
      setChecks(await api<Endpoint[]>(`/api/certs/${encodeURIComponent(cert.name)}/verify`))
    } catch (e) {
      setVerifyError(e instanceof ApiError ? e.message : 'Request failed')
    } finally {
      setVerifying(false)
    }
  }

  return (
    <li className="cert-row" data-status={cert.status}>
      <div className="cert-head">
        <strong className="cert-name">{cert.name}</strong>
        {cert.staging && <Badge tone="warn">Staging</Badge>}
        <span className="muted">status</span> <Badge tone={TONE[cert.status]} dot>{cert.status}</Badge>
        {scope && <span className="muted">{`for ${scope}, ${cert.challenge ?? 'default challenge'}`}</span>}
      </div>
      <p className="cert-names">{cert.names.length ? cert.names.join(', ') : 'No names yet'}</p>
      <p className="cert-facts">
        {cert.not_after ? `expires ${cert.not_after.slice(0, 10)} (${cert.days_left} days left)` : 'not issued'}
        {check?.backoff && ', retrying after 24 h'}
        {check?.needs_issue && check.reason && <span className="muted">{` — ${check.reason}`}</span>}
      </p>
      {cert.last_error && (cert.status === 'failed'
        ? <p className="cert-error" role="alert">{cert.last_error}</p>
        : <p className="cert-error muted">{`Last error: ${cert.last_error}`}</p>)}
      <div className="actions row">
        <Button size="sm" disabled={busy} onClick={() => onRenew(cert.name)}>{`Renew ${cert.name}`}</Button>
        <Button size="sm" busy={verifying} onClick={() => void verify()}>{`Verify ${cert.name}`}</Button>
        {cert.kind !== 'host' && (
          <Button size="sm" variant="danger" disabled={busy} onClick={() => onRemove(cert.name)}>{`Remove ${cert.name}`}</Button>
        )}
      </div>
      {error && <p className="cert-error" role="alert">{error}</p>}
      {verifyError && <p className="cert-error" role="alert">{verifyError}</p>}
      {checks && (
        <ul className="checks" aria-label={`Verify ${cert.name}`}>
          {checks.length === 0 && <li>Nothing to check.</li>}
          {checks.map((c) => (
            <li key={c.endpoint} data-status={CHECK[c.state]}>
              {`${c.endpoint}: ${c.state}`}
              {c.state === 'mismatch' && ` (serves ${c.served ?? 'nothing'}, expected ${c.expected})`}
            </li>
          ))}
        </ul>
      )}
    </li>
  )
}
