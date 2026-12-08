import { useId, useState } from 'react'
import { ApiError, post, type Schemas } from '../../../api/client'
import { JobView } from '../../../components/JobView'
import { Button } from '../../../components/ui/Button'
import { Field, Input } from '../../../components/ui/Field'
import { preflight, put, type Shared, type StepProps } from '../steps'

type Mode = NonNullable<Schemas['SetupValues']['v6_mode']>

const MODES: [Mode, string][] = [['nat66', 'NAT66 (recommended)'], ['ula', 'ULA'], ['off', 'Off'], ['routed', 'Routed']]
const NOTES: Partial<Record<Mode, string>> = {
  routed: 'Routed needs a delegated prefix (or NDP proxy) routed to this host, and a firewall policy.',
  off: 'Containers get IPv4 only.',
}

export function NetworkSummary({ shared }: { shared: Shared }) {
  return <p>Network: IPv6 mode {shared.values.v6_mode ?? 'nat66'}.</p>
}

export function NetworkStep({ shared, onDone, onBack }: StepProps) {
  const [mode, setMode] = useState<Mode>(shared.values.v6_mode ?? 'nat66')
  const [v4, setV4] = useState('')
  const [v6, setV6] = useState('')
  const [warning, setWarning] = useState<string | null>(null)
  const [checks, setChecks] = useState<Schemas['CheckOut'][]>([])
  const [error, setError] = useState<string | null>(null)
  const [jobId, setJobId] = useState<number | null>(null)
  const [failed, setFailed] = useState(false)
  const running = jobId !== null && !failed
  const id = useId()

  const values = (m: Mode): Shared['values'] => ({
    ...shared.values, v6_mode: m, v4_subnet: v4, v6_subnet: v6,
  })

  async function guard(fn: () => Promise<void>) {
    setError(null)
    try {
      await fn()
    } catch (e) {
      if (e instanceof ApiError && e.code === 'already_configured') return onDone()
      setError(e instanceof ApiError ? e.message : 'Request failed')
    }
  }

  const check = (m: Mode) =>
    guard(async () => {
      const r = await preflight(values(m))
      setWarning(r.ula_warning)
      setChecks(r.checks.filter((c) => !c.id.startsWith('storage.')))
    })

  const apply = () =>
    guard(async () => {
      put(shared, { values: values(mode) })
      const body = { ...Object.fromEntries(Object.entries(shared.values).filter(([, x]) => x)), fix_ownership: shared.fix }
      const id = (await post<Schemas['JobAccepted']>('/api/system/setup', body)).job_id
      setFailed(false)
      setJobId(id)
    })

  const needsSubnet = mode === 'routed' && !v6.trim()
  return (
    <form onSubmit={(e) => { e.preventDefault(); void apply() }}>
      <fieldset className="setup-choice">
        <legend>IPv6 mode</legend>
        {MODES.filter(([m]) => m !== 'routed').map(([m, label]) => (
          <label key={m}>
            <input type="radio" name="v6" checked={mode === m} onChange={() => { setMode(m); if (m === 'ula') void check(m) }} />
            {label}
          </label>
        ))}
        <details>
          <summary>Advanced</summary>
          <label>
            <input type="radio" name="v6" checked={mode === 'routed'} onChange={() => setMode('routed')} />
            Routed
          </label>
          <Field label="IPv4 subnet (optional)" id={`${id}-v4`}>
            <Input value={v4} onChange={(e) => setV4(e.target.value)} />
          </Field>
          <Field label="IPv6 subnet (optional)" id={`${id}-v6`}>
            <Input value={v6} onChange={(e) => setV6(e.target.value)} />
          </Field>
        </details>
      </fieldset>
      {mode === 'ula' && warning && <p className="muted">{warning}</p>}
      {NOTES[mode] && <p className="muted">{NOTES[mode]}</p>}
      {needsSubnet && <p role="alert">Routed mode requires an IPv6 subnet.</p>}
      <div className="actions row">
        <Button onClick={() => void check(mode)}>Check</Button>
      </div>
      <ul className="checks" aria-label="Network checks">
        {checks.map((c) => <li key={c.id} data-status={c.status}>{`${c.id}: ${c.status}, ${c.summary}`}{c.hint && ` (${c.hint})`}</li>)}
      </ul>
      {error && <p role="alert">{error}</p>}
      {/* a failed job's log stays on screen; Continue starts a new one */}
      {jobId !== null && <JobView key={jobId} jobId={jobId} onEnd={(s) => (s === 'succeeded' ? onDone() : setFailed(true))} />}
      {failed && <p role="alert">Setup did not finish; see the log above, then Continue to retry.</p>}
      <div className="actions setup-foot">
        <Button onClick={onBack} disabled={running}>Back</Button>
        <Button type="submit" variant="primary" disabled={needsSubnet || running}>Continue</Button>
      </div>
    </form>
  )
}
