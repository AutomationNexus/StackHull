import { useId, useState } from 'react'
import type { FormEvent } from 'react'
import { api, fieldMessage, type Schemas } from '../../../api/client'
import { useAction } from '../../../api/useAction'
import { useApi } from '../../../api/useApi'
import { Field, Input } from '../../../components/ui/Field'
import { Button } from '../../../components/ui/Button'
import { baseUrlError } from '../../../lib/observe'
import { put, type Shared, type StepProps } from '../steps'

type RoleChoice = NonNullable<Shared['federation']>['role']

const CHOICES: { value: RoleChoice; title: string; description: string; diagram: string }[] = [
  {
    value: 'off',
    title: 'Standalone (default, recommended)',
    description: 'This install stands alone; nothing is shared with other sites.',
    diagram: 'this site',
  },
  {
    value: 'hub',
    title: 'Hub',
    description: 'Receives the metrics and logs that the agents you register push to it, and shows the sites in one read-only Fleet view.',
    diagram: 'hub  ←  site A, site B',
  },
  {
    value: 'spoke',
    title: 'Spoke',
    description: 'Pushes this site’s metrics and logs to one hub, with a push token that hub mints.',
    diagram: 'this site  →  hub',
  },
]

export function RoleSummary({ shared }: { shared: Shared }) {
  const fed = shared.federation
  if (!fed || fed.role === 'off') return <p>Federation: Standalone.</p>
  if (fed.role === 'hub') return <p>Federation: Hub.</p>
  return <p>{`Federation: Spoke${fed.hubUrl ? ` (pushes to ${fed.hubUrl})` : ''}.`}</p>
}

export function RoleStep({ shared, onDone, onBack }: StepProps) {
  const id = useId()
  const [choice, setChoice] = useState<RoleChoice>(shared.federation?.role ?? 'off')
  const [hubUrl, setHubUrl] = useState(shared.federation?.hubUrl ?? '')
  const [problem, setProblem] = useState<string | null>(null)
  const { error, failure, pending, run } = useAction()
  // Token guidance waits for the hub's word that its receiver is there; an unanswered question counts as "not yet".
  const push = useApi<Schemas['PushStatus']>('/api/observe/push')
  const receiverReady = push.data?.receiver_ready === true

  const submit = (e: FormEvent) => {
    e.preventDefault()
    void run(async () => {
      const bad = choice === 'spoke' ? baseUrlError(hubUrl, 'A spoke') : undefined
      setProblem(bad ?? null)
      if (bad) return

      if (choice === 'off') {
        // Leaving a saved hub or spoke for standalone must clear the server role; on a fresh standalone
        // install no write is needed at all.
        if (shared.federation && shared.federation.role !== 'off') {
          await api('/api/settings/federation', { method: 'PUT', body: { role: 'off' } })
        }
        put(shared, { federation: { role: 'off' } })
      } else if (choice === 'hub') {
        await api('/api/settings/federation', { method: 'PUT', body: { role: 'hub' } })
        put(shared, { federation: { role: 'hub' } })
      } else {
        const url = hubUrl.trim()
        await api('/api/settings/federation', { method: 'PUT', body: { role: 'spoke', hub_url: url } })
        put(shared, { federation: { role: 'spoke', hubUrl: url } })
      }
      onDone()
    })
  }

  return (
    <form onSubmit={submit}>
      <fieldset className="setup-choice">
        <legend>How should this install take part in federation?</legend>
        {CHOICES.map((c) => (
          <div key={c.value} className="role-option">
            <label>
              <input type="radio" name={`${id}-role`} value={c.value} checked={choice === c.value}
                disabled={pending} aria-describedby={`${id}-${c.value}-desc`}
                onChange={() => { setChoice(c.value); setProblem(null) }} />
              {c.title}
            </label>
            <p className="field-help" id={`${id}-${c.value}-desc`}>{c.description}</p>
            <p className="role-diagram" aria-hidden="true">{c.diagram}</p>
          </div>
        ))}
      </fieldset>

      {choice === 'hub' && (
        <p className="muted">
          {receiverReady
            ? 'Add each site or host as an agent later in Settings → Observe, and mint its push token there. Nothing is received until an agent holds a token.'
            : 'Add each site or host as an agent later in Settings → Observe. Agents can be registered now; push tokens become available when the push receiver ships.'}
        </p>
      )}

      {choice === 'spoke' && (
        <div className="stack">
          <h3>The hub</h3>
          <Field label="Hub URL" id={`${id}-hub-url`}
            help="Where this install pushes, as it reaches the hub: https://host[:port], no path."
            error={problem ?? fieldMessage(failure, 'hub_url')}>
            <Input id={`${id}-hub-url`} value={hubUrl} placeholder="https://hub.example.com" inputMode="url"
              disabled={pending} onChange={(e) => { setHubUrl(e.target.value); setProblem(null) }} />
          </Field>
          {receiverReady ? (
            <p className="muted">
              This install pushes nothing until it holds a push token. On the hub, add this install as an agent of kind
              Site in Settings → Observe and mint its token (or run <code>hull observe agent token mint &lt;id&gt;</code>{' '}
              there), then store the value on this host with <code>hull federation push-token set</code>. The setup
              wizard does not take the token; Settings → Observe shows whether it is stored.
            </p>
          ) : (
            <p className="muted">
              This install pushes nothing yet: push tokens become available when the push receiver ships, so there
              is no token to store. Settings → Observe will show whether one is stored once it does.
            </p>
          )}
        </div>
      )}

      {error && <p role="alert">{error}</p>}
      <div className="actions setup-foot">
        <Button onClick={onBack} disabled={pending}>Back</Button>
        <Button type="submit" variant="primary" busy={pending}>Continue</Button>
      </div>
    </form>
  )
}
