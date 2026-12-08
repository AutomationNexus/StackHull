import { useRef, useState, type FormEvent } from 'react'
import { api, ApiError, post, type Schemas } from '../../api/client'
import { Button } from '../ui/Button'
import { Field, Input, Select, Toggle } from '../ui/Field'

const CHALLENGES = [
  { value: 'http01', label: 'HTTP-01' },
  { value: 'dns01_cloudflare', label: 'Cloudflare DNS-01' },
] as const

/**
 * Adds a named certificate (`POST /api/certs`, which needs a recent sign-in: the API client opens
 * the ReauthDialog on `reauth_required` and retries once). A typed DNS token then goes to
 * `PUT /api/certs/cloudflare-token?name=<name>` in the body only — it is read from the input at
 * submit time, cleared right after, and never held in state, logged or put in a URL.
 */
export function CertAddForm({ onAdded }: { onAdded: () => void }) {
  const [name, setName] = useState('')
  const [base, setBase] = useState('')
  const [challenge, setChallenge] = useState<string>('http01')
  const [wildcard, setWildcard] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const token = useRef<HTMLInputElement>(null)
  const dns = challenge === 'dns01_cloudflare'

  async function submit(e: FormEvent) {
    e.preventDefault()
    setError(null)
    setBusy(true)
    const n = name.trim()
    let added = false
    try {
      await post<Schemas['CertOut']>('/api/certs', {
        name: n, base_domain: base.trim().toLowerCase(), wildcard: dns && wildcard, challenge,
      })
      added = true
      const typed = (token.current?.value ?? '').trim()
      if (token.current) token.current.value = ''
      if (dns && typed) {
        await api(`/api/certs/cloudflare-token?name=${encodeURIComponent(n)}`, { method: 'PUT', body: { token: typed } })
      }
      setName('')
      setBase('')
      setWildcard(false)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Request failed')
    } finally {
      setBusy(false)
      if (added) onAdded()
    }
  }

  return (
    <form className="cert-add" aria-label="Add certificate" onSubmit={(e) => void submit(e)}>
      <div className="cert-add-grid">
        <Field label="Name" id="cert-add-name" help="Lower-case letters, digits and dashes.">
          <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="media" required />
        </Field>
        <Field label="Base domain" id="cert-add-base">
          <Input value={base} onChange={(e) => setBase(e.target.value)} placeholder="apps.example.com" required />
        </Field>
        <Field label="Challenge" id="cert-add-challenge">
          <Select options={CHALLENGES} value={challenge}
            onChange={(e) => { setChallenge(e.target.value); if (e.target.value !== 'dns01_cloudflare') setWildcard(false) }} />
        </Field>
      </div>
      <Toggle label="Wildcard certificate" checked={wildcard} disabled={!dns} onChange={(e) => setWildcard(e.target.checked)} />
      <p className="muted">
        {dns
          ? 'A wildcard covers every host under the base domain; without one, the names are the hosts of the apps assigned to it.'
          : 'HTTP-01 needs every host of this certificate to reach this edge on port 80, and cannot issue a wildcard.'}
      </p>
      {dns && (
        <Field label="Cloudflare API token for this certificate" id="cert-add-token"
          help="Optional; without one the shared Cloudflare token is used.">
          {/* a plain input: Input takes no ref, and the value is read from the DOM, never from state */}
          <input id="cert-add-token" type="password" ref={token} autoComplete="off" aria-describedby="cert-add-token-help" />
        </Field>
      )}
      {error && <p role="alert">{error}</p>}
      <div className="actions row">
        <Button type="submit" variant="primary" busy={busy} disabled={!name.trim() || !base.trim()}>Add certificate</Button>
      </div>
    </form>
  )
}
