import { useId, useState } from 'react'
import type { FormEvent } from 'react'
import { api, describeError, fieldMessage, post } from '../../../api/client'
import { useAction } from '../../../api/useAction'
import { Alert } from '../../../components/ui/Alert'
import { Button } from '../../../components/ui/Button'
import { Field, Input } from '../../../components/ui/Field'
import { SITE_ID, siteNameError, targetError, tokenError } from '../../../lib/federation'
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
    description: 'Reads the sites you list and shows them together in one read-only Fleet view.',
    diagram: 'hub  ←  site A, site B',
  },
  {
    value: 'spoke',
    title: 'Spoke',
    description: 'Serves this site’s metrics to one hub that holds this site’s token.',
    diagram: 'hub  →  this site',
  },
]

const SITE_ID_ERROR = 'Use 1-32 lowercase letters, digits or interior hyphens.'

export function RoleSummary({ shared }: { shared: Shared }) {
  const fed = shared.federation
  if (!fed || fed.role === 'off') return <p>Federation: Standalone.</p>
  if (fed.role === 'hub') return <p>Federation: Hub.</p>
  return <p>{`Federation: Spoke${fed.siteId ? ` (${fed.siteId})` : ''}.`}</p>
}

export function RoleStep({ shared, onDone, onBack }: StepProps) {
  const id = useId()
  const [choice, setChoice] = useState<RoleChoice>(shared.federation?.role ?? 'off')
  const [firstId, setFirstId] = useState('')
  const [firstName, setFirstName] = useState('')
  const [firstTarget, setFirstTarget] = useState('')
  const [firstToken, setFirstToken] = useState('')
  const [spokeId, setSpokeId] = useState(shared.federation?.siteId ?? '')
  const [spokeName, setSpokeName] = useState('')
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [phase, setPhase] = useState<'form' | 'mint'>('form')
  const [minted, setMinted] = useState<string | null>(null)
  const [copied, setCopied] = useState(false)
  const [partialError, setPartialError] = useState<string | null>(null)
  const { error, failure, pending, run } = useAction()

  const clearErrors = () => {
    setErrors({})
    setPartialError(null)
  }

  const wantsFirstSite = () =>
    [firstId, firstName, firstTarget, firstToken].some((value) => value.trim() !== '')

  const validate = (): Record<string, string> => {
    const out: Record<string, string> = {}
    if (choice === 'hub' && wantsFirstSite()) {
      const siteId = firstId.trim()
      if (!SITE_ID.test(siteId)) out.id = SITE_ID_ERROR
      const name = siteNameError(firstName)
      if (name) out.name = name
      const badTarget = targetError(firstTarget)
      if (badTarget) out.target = badTarget
      if (firstToken !== '') {
        const badToken = tokenError(firstToken)
        if (badToken) out.token = badToken
      }
    }
    if (choice === 'spoke') {
      const siteId = spokeId.trim()
      if (!SITE_ID.test(siteId)) out.id = SITE_ID_ERROR
      if (spokeName.trim()) {
        const name = siteNameError(spokeName)
        if (name) out.name = name
      }
    }
    return out
  }

  const submit = (e: FormEvent) => {
    e.preventDefault()
    setPartialError(null)
    void run(async () => {
      const nextErrors = validate()
      setErrors(nextErrors)
      if (Object.keys(nextErrors).length) return

      if (choice === 'off') {
        // Leaving a saved hub (or spoke) for standalone must clear the server role and any hub sites;
        // on a fresh standalone install no write is needed at all.
        if (shared.federation && shared.federation.role !== 'off') {
          await api('/api/settings/federation', { method: 'PUT', body: { role: 'off', sites: [] } })
        }
        put(shared, { federation: { role: 'off' } })
        onDone()
        return
      }

      if (choice === 'hub') {
        const withSite = wantsFirstSite()
        const token = firstToken.trim()
        const site = {
          id: firstId.trim().toLowerCase(),
          name: firstName.trim(),
          target: firstTarget.trim(),
          enabled: true,
        }
        await api('/api/settings/federation', {
          method: 'PUT',
          body: withSite ? { role: 'hub', sites: [site] } : { role: 'hub' },
        })
        put(shared, { federation: { role: 'hub' } })
        if (withSite && token) {
          try {
            await api(`/api/federation/sites/${encodeURIComponent(site.id)}/token`, {
              method: 'PUT',
              body: { token },
            })
          } catch (e) {
            setPartialError(`The site was saved, but its token was not stored: ${describeError(e)}`)
            return
          }
          setFirstToken('')
        }
        onDone()
        return
      }

      const siteId = spokeId.trim().toLowerCase()
      const name = spokeName.trim()
      // Clear any hub site list in the same patch: a non-hub with stored sites fails validation.
      await api('/api/settings/federation', { method: 'PUT', body: { role: 'spoke', sites: [] } })
      put(shared, { federation: { role: 'spoke' } })
      await api('/api/settings/site', {
        method: 'PUT',
        body: name ? { id: siteId, name } : { id: siteId },
      })
      put(shared, { federation: { role: 'spoke', siteId } })
      setPhase('mint')
    })
  }

  const generate = () =>
    run(async () => {
      const answer = await post<Record<string, string>>('/api/federation/token')
      setMinted(answer.token)
      setCopied(false)
    })

  const copy = async () => {
    if (!minted) return
    if (!navigator.clipboard) { setCopied(false); return }
    try {
      await navigator.clipboard.writeText(minted)
      setCopied(true)
    } catch {
      setCopied(false) // the field is selectable; copying is a convenience, not the only way
    }
  }

  if (phase === 'mint') {
    return (
      <div className="stack">
        <h3>Site token</h3>
        <p>
          Mint this site’s token, then paste it on the hub so the hub can read this site’s metrics.
          Each site keeps its own token.
        </p>
        <p className="muted">
          In Settings → Federation on the hub, add the site and paste this token, or run{' '}
          <code>{'hull federation site add <site-id> "<name>" <target> --token-stdin'}</code> with the token on
          standard input.
        </p>
        {(error ?? partialError) && <p role="alert">{error ?? partialError}</p>}
        <div className="fleet-token-actions">
          <Button variant="primary" busy={pending} onClick={() => void generate()}>Mint token</Button>
        </div>
        {minted && (
          <div>
            <input className="fleet-token-value" readOnly value={minted} aria-label="New federation token"
              onFocus={(e) => e.currentTarget.select()} />
            <div className="fleet-token-actions">
              <Button onClick={() => void copy()}>Copy</Button>
              {copied && <span role="status">Copied.</span>}
            </div>
            <Alert tone="warn">This token is shown once. Copy it now; a later visit only reports that one is present.</Alert>
          </div>
        )}
        <div className="actions setup-foot">
          <Button onClick={onBack} disabled={pending}>Back</Button>
          <Button onClick={onDone} disabled={pending}>Continue without a token</Button>
          {minted && <Button variant="primary" onClick={onDone} disabled={pending}>Continue</Button>}
        </div>
      </div>
    )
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
                onChange={() => { setChoice(c.value); clearErrors() }} />
              {c.title}
            </label>
            <p className="field-help" id={`${id}-${c.value}-desc`}>{c.description}</p>
            <p className="role-diagram" aria-hidden="true">{c.diagram}</p>
          </div>
        ))}
      </fieldset>

      {choice === 'hub' && (
        <div className="stack">
          <h3>First site (optional)</h3>
          <p className="muted">
            Skip this now and add sites later in Settings → Federation. Fill it in to start with one site.
          </p>
          <Field label="Site id" id={`${id}-hub-id`} help="1-32 lowercase letters, digits or interior hyphens; the id the spoke reports."
            error={errors.id ?? fieldMessage(failure, 'id')}>
            <Input id={`${id}-hub-id`} value={firstId} placeholder="node-b" disabled={pending}
              onChange={(e) => { clearErrors(); setFirstId(e.target.value.toLowerCase()) }} />
          </Field>
          <Field label="Name" id={`${id}-hub-name`} help="What people read in the fleet view."
            error={errors.name ?? fieldMessage(failure, 'name')}>
            <Input id={`${id}-hub-name`} value={firstName} placeholder="Node B" disabled={pending}
              onChange={(e) => { clearErrors(); setFirstName(e.target.value) }} />
          </Field>
          <Field label="Target" id={`${id}-hub-target`} help="https://host[:port], no path."
            error={errors.target ?? fieldMessage(failure, 'target')}>
            <Input id={`${id}-hub-target`} value={firstTarget} placeholder="https://node-b.example.com"
              inputMode="url" disabled={pending}
              onChange={(e) => { clearErrors(); setFirstTarget(e.target.value) }} />
          </Field>
          <Field label="Token" id={`${id}-hub-token`} help="Optional; mint it on the spoke. You can also paste it later in Settings → Federation."
            error={errors.token ?? fieldMessage(failure, 'token')}>
            <Input id={`${id}-hub-token`} type="password" autoComplete="off" value={firstToken} disabled={pending}
              placeholder="spoke token"
              onChange={(e) => { clearErrors(); setFirstToken(e.target.value) }} />
          </Field>
        </div>
      )}

      {choice === 'spoke' && (
        <div className="stack">
          <h3>This site</h3>
          <Field label="Site id" id={`${id}-spoke-id`} help="1-32 lowercase letters, digits or interior hyphens; the id the hub lists."
            error={errors.id ?? fieldMessage(failure, 'id')}>
            <Input id={`${id}-spoke-id`} value={spokeId} placeholder="node-b" disabled={pending}
              onChange={(e) => { clearErrors(); setSpokeId(e.target.value.toLowerCase()) }} />
          </Field>
          <Field label="Display name" id={`${id}-spoke-name`} help="Optional; what people read in the fleet view."
            error={errors.name ?? fieldMessage(failure, 'name')}>
            <Input id={`${id}-spoke-name`} value={spokeName} placeholder="Node B" disabled={pending}
              onChange={(e) => { clearErrors(); setSpokeName(e.target.value) }} />
          </Field>
        </div>
      )}

      {(error ?? partialError) && <p role="alert">{error ?? partialError}</p>}
      <div className="actions setup-foot">
        <Button onClick={onBack} disabled={pending}>Back</Button>
        <Button type="submit" variant="primary" busy={pending}>Continue</Button>
      </div>
    </form>
  )
}
