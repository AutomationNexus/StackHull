import { useId, useRef, useState, type FormEvent } from 'react'
import { Link } from 'react-router'
import { ApiError, describeError, post, type Schemas } from '../api/client'
import { InstallSettings, type InstallChoices } from '../pages/apps/fields/InstallSettings'
import { exposureOf, fieldErrors } from '../pages/apps/fields/model'
import { appLine } from '../pages/store/appLines'
import { AppIcon } from './AppIcon'
import { edgeShown, edgeStuck, type Edge } from './edge'
import { EdgeLine } from './EdgeLine'
import { NEEDS_DOMAIN, acceptNote, loginNote, riskLines } from './exposure'
import { InstallFacts } from './InstallFacts'
import { conflictLine, readConflicts } from './portConflicts'
import { AppFolders, type AppFolder } from './storage/AppFolders'
import { Badge } from './ui/Badge'
import { Button } from './ui/Button'
import { Disclosure } from './ui/Disclosure'
import { modalProps, useModal } from './useModal'

type Preview = Schemas['InstallPreview']
type Row = Record<string, unknown>
const text = (v: unknown) => (typeof v === 'string' ? v : '')
const list = (v: unknown): string[] => (Array.isArray(v) ? v.map(String) : [])

interface Props {
  preview: Preview
  name: string
  hasIcon?: boolean
  onClose: () => void
  onStarted: (jobId: number) => void
}

/** What an install needs, connects to, stores, exposes and protects; Confirm queues `app.install`.
    The head and the foot stay in view and only the middle scrolls, so Confirm install is always on screen. The middle
    starts with the facts in plain words, then everything the operator must see or answer before the click (warnings,
    the edge, port clashes, a route takeover, one-shot secrets); the choices (Advanced) and the exact lists (Details)
    are folded. A warning is never inside a fold, and an error shows above the foot, outside the scrolled middle.
    the preview's exposure is the one a new install takes (the LAN fallback with no domain), so Advanced
    starts on it. An app that needs a domain cannot be confirmed until the operator picks an exposure under Advanced
    (the API refuses it otherwise). A LAN port that puts something at risk (no login of its own, a first
    visitor who becomes the administrator, no https) carries one warning line per risk, in the server's words, and
    Confirm then sends `acknowledge`: the API refuses a risky LAN install without it, and a 422 shows its message.
    so does a domain with no StackHull sign-in in front of the app (its own login is the only one):
    the first visitor to open it becomes its admin, so it is said in the domain's words.
    a manifest `install_note` (Immich's RAM) is shown under the summary; it is advice, never a gate.
    An app that goes behind the edge (Traefik) shows the edge's state under the facts: it is installed and
    started with the app when it is absent or stopped. When it cannot come up the install would stop before it touches
    the app, so Confirm is off while that is so, with the reason, and the two ways out are one click each: Repair edge
    (the repair job is followed here, then the preview is read again) and Install on LAN instead. The preview is read
    again, for its `edge` block, whenever the exposure changes: the edge is needed for a domain and not for a LAN port. */
export function InstallDialog({ preview, name, hasIcon, onClose, onStarted }: Props) {
  const ref = useModal()
  const reason = useId()
  const edgeReason = useId()
  const [secrets, setSecrets] = useState<Record<string, string>>({})
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [choices, setChoices] = useState<InstallChoices>({})
  const [takeOver, setTakeOver] = useState(false)
  const [edge, setEdge] = useState<Edge | undefined>(preview.edge)
  const asked = useRef(0)
  const routes = preview.route_takeovers ?? []
  const { storage = {}, exposure = {}, auth = {} } = preview as { storage?: Row; exposure?: Row; auth?: Row }
  const conflicts = readConflicts(preview.port_conflicts)
  const folders = (storage.folders ?? []) as AppFolder[]
  const line = appLine(preview.app)
  const badge = storage.hardlink as { status?: string; summary?: string } | null | undefined
  const where = exposureOf(exposure)
  const lanMessages = (exposure.lan_risk_messages ?? {}) as Record<string, string>
  const domainMessages = (exposure.domain_risk_messages ?? {}) as Record<string, string>
  const chosen = choices.exposure ?? where.mode // `choices.exposure` is set only once it differs from the preview's
  // only a new install is refused: an installed app keeps the exposure it has, whatever a manifest default says
  const blocked = !preview.installed && exposure.needs_domain === true && choices.exposure === undefined
  const otherChoice = where.allowed.some((x) => x !== where.mode)
  const stuck = edgeStuck(edge) // the install would stop on the edge before it touches the app
  const lanAllowed = where.allowed.includes('lan') && chosen !== 'lan'
  // the risks the API names for the placement in force; shown, and so acknowledged, only while it is in force: a LAN
  // port (any of the three), or a domain once the app's own login is the only one in front of it (`auth_mode: app`)
  const authMode = choices.auth_mode ?? text(auth.mode)
  // an app with its own login says so; a login-policy app's first install renders the StackHull sign-in and
  // moves to its own login once StackHull confirms it
  const login = loginNote({
    own_login: exposure.own_login === true,
    // the StackHull sign-in is never in front of a LAN port: there the app's own login is the only one
    mode: chosen === 'lan' && auth.login_policy !== true ? 'app' : authMode,
    login_policy: auth.login_policy === true,
    creates_admin: auth.creates_admin === true,
    installed: preview.installed,
  })
  const risks = chosen === 'lan' ? riskLines({ lan_risks: Object.keys(lanMessages), lan_risk_messages: lanMessages })
    : chosen === 'domain' && authMode === 'app'
      ? riskLines({ install_exposure: 'domain', lan_risks: Object.keys(domainMessages), domain_risk_messages: domainMessages })
      : []

  /** Reads the preview again for its `edge` block only: the rest is what the dialog shows and the choices were made on.
      `clear`: a failed read leaves nothing to say (the old block was about another exposure), and the install itself
      refuses with its reason; `keep`: the block stays (after a repair), so Repair edge can be tried again. A read
      that a newer one has overtaken is dropped. A daemon with no `edge` block (it is optional in the schema) has no
      line and nothing to read. */
  async function reloadEdge(exposure: string | undefined, failed: 'clear' | 'keep') {
    if (!preview.edge) return
    const turn = ++asked.current
    const query = exposure ? `?exposure=${encodeURIComponent(exposure)}` : ''
    try {
      const fresh = await post<Preview>(`/api/apps/${preview.app}/install/preview${query}`)
      if (turn === asked.current) setEdge(fresh.edge)
    } catch {
      if (turn === asked.current && failed === 'clear') setEdge(undefined)
    }
  }

  // the Advanced section's choices are replaced whole; a changed exposure is what the edge line depends on
  function choose(next: InstallChoices) {
    setChoices(next)
    if (next.exposure !== choices.exposure) void reloadEdge(next.exposure ?? (where.mode || undefined), 'clear')
  }

  function installOnLan() {
    setChoices((c) => {
      const next = { ...c }
      if (where.mode === 'lan') delete next.exposure // the preview's own exposure is never sent as a choice
      else next.exposure = 'lan'
      return next
    })
    void reloadEdge('lan', 'clear')
  }

  async function submit(e: FormEvent) {
    e.preventDefault()
    setBusy(true)
    setError(null)
    const given = Object.fromEntries(Object.entries(secrets).filter(([, v]) => v !== ''))
    setSecrets({}) // a one-shot value is never kept after the submit
    const body: Record<string, unknown> = { with_requires: preview.missing_requires.length > 0, ...choices }
    if (Object.keys(given).length > 0) body.secrets = given
    if (takeOver && routes.length > 0) body.take_over_route = routes[0]
    if (risks.length > 0) body.acknowledge = [preview.app] // the warning above is on screen: this click accepts it
    try {
      const r = await post<Schemas['JobAccepted']>(`/api/apps/${preview.app}/install`, body)
      onStarted(r.job_id)
    } catch (err) {
      const found = Object.entries(fieldErrors(err)).map(([k, v]) => `${k}: ${v.join(' ')}`).join('; ')
      // a custom app's guardrails are confirmed by saving its definition, not by this dialog
      const again = err instanceof ApiError && err.code === 'guardrail_confirmation_required'
        ? '. Open the custom app and save it again to confirm.' : ''
      setError(err instanceof ApiError ? (found || describeError(err)) + again : 'Request failed')
      setBusy(false)
    }
  }

  return (
    <dialog ref={ref} className="wide app-dialog install-dialog" aria-label="Install summary" {...modalProps(busy, onClose)}>
      <form onSubmit={submit}>
        <header className="dlg-head">
          <AppIcon id={preview.app} name={name} hasIcon={hasIcon} />
          <div>
            <h2>{`Install ${name}`}</h2>
            {line && <p>{line}</p>}
          </div>
        </header>
        <div className="dlg-body">
          <InstallFacts preview={preview} exposure={chosen} url={choices.exposure ? '' : text(exposure.url)} authMode={authMode}
            login={login} folders={folders} bypassPaths={list(auth.bypass_paths)} />
          {/* the manifest's advisory line about the install's cost; shown, and never a gate */}
          {text(preview.install_note) && <p role="note" className="muted">{text(preview.install_note)}</p>}

          {blocked && (
            <p id={reason} role="status" data-tone="warn">
              {`${NEEDS_DOMAIN}: `}
              <Link className="inline-link" to="/settings/domain">set a domain in Settings, Domain</Link>
              {otherChoice ? ', or choose another exposure under Advanced.' : '.'}
            </p>
          )}
          {risks.map((r) => <p key={r.code} role="status" data-tone="warn">{r.text}</p>)}
          {risks.length > 0 && <p className="muted">{acceptNote([name], risks.length)}</p>}
          {edgeShown(edge) && (
            <EdgeLine edge={edge} what="app" reasonId={edgeReason}
              onRepaired={() => void reloadEdge(choices.exposure, 'keep')} onLan={lanAllowed ? installOnLan : undefined} />
          )}
          {conflicts.length > 0 && (
            <section>
              <h3>Ports</h3>
              <ul aria-label="Port clashes">
                {conflicts.map((c) => {
                  const line = conflictLine(c)
                  return <li key={`${c.container}-${c.container_port}-${c.proto}-${c.host_port}`} data-tone={line.tone}>{line.text}</li>
                })}
              </ul>
            </section>
          )}

          {routes.length > 0 && (
            <label className="dialog-secret">
              <input type="checkbox" checked={takeOver} onChange={(e) => setTakeOver(e.target.checked)} />
              {` Replace external route ${routes[0]}`}
              <small>{' The route is removed for this install and put back if it fails.'}</small>
            </label>
          )}
          {(preview.one_shot ?? []).map((n) => (
            <label key={n} className="dialog-secret">
              {preview.one_shot_labels?.[n] ?? n}
              <input type="password" autoComplete="off" value={secrets[n] ?? ''}
                onChange={(e) => setSecrets({ ...secrets, [n]: e.target.value })} />
            </label>
          ))}

          <Disclosure title="Advanced" summary="Change the address, the login and the options of this app">
            <InstallSettings preview={preview} name={name} exposure={chosen} onChange={choose} />
          </Disclosure>
          <Disclosure title="Details" summary="What it needs and connects to, its folders and ports">
            <h3>Requires</h3>
            {preview.requires.length === 0 && <p>Nothing else.</p>}
            <ul>
              {preview.requires.map((r) => (
                <li key={text(r.app)}>{`${text(r.app)}: ${r.installed ? 'installed' : 'will be installed'}`}</li>
              ))}
            </ul>
            <p className="muted">{`Install ${preview.order.join(', ')}.`}</p>

            <h3>Will connect to</h3>
            {preview.will_connect_to.length === 0 && <p>No links.</p>}
            <ul>
              {preview.will_connect_to.map((l) => (
                <li key={`${l.consumer}-${l.provider}-${l.capability}`}>
                  {`${l.consumer} uses ${l.provider} for ${l.capability} (${l.mode === 'manual' ? 'manual step' : l.mode})`}
                </li>
              ))}
            </ul>

            <h3>Storage</h3>
            <AppFolders folders={folders} installed={preview.installed} custom={preview.app.startsWith('custom-')}
              extra={badge ? [{ term: 'Hardlinks', value: <><Badge tone={badge.status === 'ok' ? 'ok' : 'warn'}>{badge.status}</Badge> {badge.summary}</> }] : []} />

            {conflicts.length === 0 && <><h3>Ports</h3><p>No host port clashes.</p></>}

            <h3>Exposure</h3>
            <p>
              {choices.exposure
                ? `${choices.exposure} (chosen under Advanced)`
                : `${text(exposure.mode)}${exposure.url ? ` at ${text(exposure.url)}` : ''}`}
            </p>

            <h3>Auth</h3>
            <p>{`Mode: ${authMode}`}</p>
          </Disclosure>
        </div>
        {error && <p role="alert" className="dlg-error">{error}</p>}
        <div className="actions dlg-foot">
          <span className="muted">You can change its settings later.</span>
          <Button onClick={onClose} disabled={busy}>Cancel</Button>
          <Button type="submit" variant="primary" busy={busy} disabled={blocked || stuck}
            aria-describedby={blocked ? reason : stuck ? edgeReason : undefined}>
            Confirm install
          </Button>
        </div>
      </form>
    </dialog>
  )
}
