import { useId, useRef, useState, type FormEvent } from 'react'
import { api, describeError, post, type Schemas } from '../../api/client'
import { modalProps, useModal } from '../useModal'
import { Button } from '../ui/Button'
import { Input, Select, Toggle } from '../ui/Field'
import { SettingRow } from '../ui/SettingRow'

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
export function CertAddForm({ onAdded, onClose }: {
  /** The certificate exists, also when storing its token failed after that. */
  onAdded: () => void
  onClose: () => void
}) {
  const ref = useModal()
  const id = useId()
  const [name, setName] = useState('')
  const [base, setBase] = useState('')
  const [challenge, setChallenge] = useState<string>('http01')
  const [wildcard, setWildcard] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [added, setAdded] = useState(false) // it exists, but its token was refused: a second add would only be a conflict
  const token = useRef<HTMLInputElement>(null)
  const dns = challenge === 'dns01_cloudflare'

  async function submit(e: FormEvent) {
    e.preventDefault()
    setError(null)
    setBusy(true)
    const n = name.trim()
    try {
      await post<Schemas['CertOut']>('/api/certs', {
        name: n, base_domain: base.trim().toLowerCase(), wildcard: dns && wildcard, challenge,
      })
      setAdded(true)
      onAdded()
      const typed = (token.current?.value ?? '').trim()
      if (token.current) token.current.value = ''
      if (dns && typed) {
        await api(`/api/certs/cloudflare-token?name=${encodeURIComponent(n)}`, { method: 'PUT', body: { token: typed } })
      }
      onClose()
    } catch (err) {
      setError(describeError(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <dialog ref={ref} className="app-dialog" aria-labelledby={id} {...modalProps(busy, onClose)}>
      <h2 id={id}>New certificate</h2>
      <form aria-label="Add certificate" onSubmit={(e) => void submit(e)}>
        <SettingRow label="Name" id="cert-add-name" help="Lower-case letters, digits and dashes.">
          <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="media" required />
        </SettingRow>
        <SettingRow label="Base domain" id="cert-add-base">
          <Input value={base} onChange={(e) => setBase(e.target.value)} placeholder="apps.example.com" required />
        </SettingRow>
        <SettingRow label="Challenge" id="cert-add-challenge" help={dns ? undefined
          : 'HTTP-01 needs every host of this certificate to reach this edge on port 80, and cannot issue a wildcard.'}>
          <Select options={CHALLENGES} value={challenge}
            onChange={(e) => { setChallenge(e.target.value); if (e.target.value !== 'dns01_cloudflare') setWildcard(false) }} />
        </SettingRow>
        {dns && (
          <>
            <SettingRow label="Wildcard certificate" id="cert-add-wildcard"
              help="A wildcard covers every host under the base domain; without one, the names are the hosts of the apps assigned to it.">
              <Toggle checked={wildcard} onChange={(e) => setWildcard(e.target.checked)} />
            </SettingRow>
            <SettingRow label="Cloudflare API token for this certificate" id="cert-add-token"
              help="Optional; without one the shared Cloudflare token is used.">
              <Input type="password" ref={token} autoComplete="off" />
            </SettingRow>
          </>
        )}
        {error && <p role="alert">{error}</p>}
        <div className="actions">
          <Button onClick={onClose} disabled={busy}>{added ? 'Close' : 'Cancel'}</Button>
          <Button type="submit" variant="primary" busy={busy} disabled={added || !name.trim() || !base.trim()}>Add certificate</Button>
        </div>
      </form>
    </dialog>
  )
}
