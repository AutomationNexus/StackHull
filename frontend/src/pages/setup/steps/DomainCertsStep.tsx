import { useState } from 'react'
import { api, ApiError, post, type Schemas } from '../../../api/client'
import { DomainCertsForm, type SavedDomain } from '../../../components/certs/DomainCertsForm'
import { JobView } from '../../../components/JobView'
import { Button } from '../../../components/ui/Button'
import { ChoiceCards, type Choice } from '../../../components/ui/ChoiceCards'
import { put, type Shared, type StepProps } from '../steps'

export function DomainCertsSummary({ shared }: { shared: Shared }) {
  const c = shared.certs
  if (!c) return <p>Domain: not set.</p>
  if (!c.domain) return <p>No domain.</p>
  const how = c.challenge === 'http01' ? 'HTTP-01' : 'Cloudflare DNS-01'
  return (
    <p>
      {`Domain: ${c.domain}; panel https://${c.panelHost}.${c.domain}; ${how}, ${c.staging ? 'staging' : 'production'}; certificate ${c.status}.`}
    </p>
  )
}

const USE: Choice<'yes' | 'no'>[] = [
  { value: 'yes', label: 'Use a domain', help: 'Apps get an https address on a domain you own.' },
  { value: 'no', label: 'No domain for now (LAN only)', help: 'Apps open on ports of this host. You can set a domain later.' },
]

export function DomainCertsStep({ shared, onDone, onBack }: StepProps) {
  const [useDomain, setUseDomain] = useState(true)
  const [saved, setSaved] = useState<SavedDomain | null>(null)
  const [jobId, setJobId] = useState<number | null>(null)
  const [failed, setFailed] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const running = jobId !== null && !failed

  async function issue(s: SavedDomain) {
    setError(null)
    try {
      const id = (await post<Schemas['JobAccepted']>('/api/certs/issue')).job_id
      setSaved(s)
      setFailed(false)
      setJobId(id)
    } catch (e) {
      setError(e instanceof ApiError ? e.message : 'Request failed')
    }
  }

  const finish = (status: string) => {
    if (saved) put(shared, { certs: { ...saved, status: status === 'succeeded' ? 'issued' : 'not issued' } })
    if (status === 'succeeded') onDone()
    else setFailed(true)
  }

  async function skip() {
    setError(null)
    try {
      await api('/api/settings/edge', { method: 'PUT', body: { domain_skipped: true } })
      put(shared, { certs: { domain: '', panelHost: '', challenge: 'http01', staging: true, status: 'none' } })
      onDone()
    } catch (e) {
      setError(e instanceof ApiError ? e.message : 'Request failed')
    }
  }

  return (
    <div>
      <fieldset className="setup-choice">
        <legend>Domain</legend>
        <ChoiceCards label="Use a domain or not" value={useDomain ? 'yes' : 'no'} options={USE} disabled={running}
          onChange={(v) => setUseDomain(v === 'yes')} />
      </fieldset>
      {useDomain ? (
        <>
          <p className="muted">
            The panel stays on the address you used for this wizard. It will also be at
            https://&lt;panel host&gt;.&lt;domain&gt;, and logging in there enables single sign-on to apps.
          </p>
          <DomainCertsForm
            submitLabel="Continue"
            busy={running}
            onSaved={issue}
            actions={<Button onClick={onBack} disabled={running}>Back</Button>}
          />
        </>
      ) : (
        <div className="actions setup-foot">
          <Button onClick={onBack}>Back</Button>
          <Button variant="primary" onClick={() => void skip()}>Continue</Button>
        </div>
      )}
      {error && <p role="alert">{error}</p>}
      {jobId !== null && <JobView key={jobId} jobId={jobId} onEnd={finish} />}
      {failed && saved && (
        <div>
          <p role="alert">Issuing the certificate failed; see the log above. Browsers will warn until one is issued.</p>
          <div className="actions row">
            <Button onClick={onDone}>Continue without a certificate</Button>
            <Button variant="primary" onClick={() => void issue(saved)}>Retry</Button>
          </div>
        </div>
      )}
    </div>
  )
}
