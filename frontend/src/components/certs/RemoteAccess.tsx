import { useId, useState } from 'react'
import { api, ApiError, type Schemas } from '../../api/client'
import { useAction } from '../../api/useAction'
import { useApi } from '../../api/useApi'
import { fieldErrors } from '../../pages/apps/fields/model'
import { Badge } from '../ui/Badge'
import { Button } from '../ui/Button'
import { CopyButton } from '../ui/CopyButton'
import { Field, Input, Toggle } from '../ui/Field'
import { checkUnicastV4 } from './addresses'

type Status = Schemas['RemoteAccessStatus']
type Edge = Schemas['EdgeSettingsResponse']
type Stored = Schemas['RemoteAccessSettings']

/** What the form edits, as typed. `bind` and `port` stay text until Save checks them. */
interface Form {
  enabled: boolean
  bind: string
  port: string
  allow: string[]
  allowPublic: boolean
}

type Part = 'bind' | 'port' | 'allow' | 'general'
type Problems = Partial<Record<Part, string[]>>

/** The API's own bound for `edge.remote_access.allow`, and the port range it accepts. */
const MAX_ALLOW = 16
const PORT_MIN = 1024
const PORT_MAX = 65535

/** RFC 1918 and the RFC 6598 shared space: what the API accepts without `allow_public`. */
function isPrivate(ip: string): boolean {
  const [a, b] = ip.split('.').map(Number)
  return a === 10 || (a === 172 && b >= 16 && b <= 31) || (a === 192 && b === 168) || (a === 100 && b >= 64 && b <= 127)
}

function formOf(s: Pick<Stored, 'enabled' | 'port' | 'allow_public'> & { bind?: string | null; allow?: string[] }, suggested?: string | null): Form {
  return { enabled: s.enabled, bind: s.bind ?? suggested ?? '', port: String(s.port), allow: s.allow ?? [], allowPublic: s.allow_public }
}

/** The body of the save, or what is wrong with the form. The API checks all of it again and is the authority. */
function check(f: Form): { body: Stored } | { problems: Problems } {
  const problems: Problems = {}
  const add = (part: Part, message: string) => { (problems[part] ??= []).push(message) }
  const bind = f.bind.trim()
  if (bind) {
    const r = checkUnicastV4(bind)
    if ('error' in r) add('bind', r.error)
    else if (bind.startsWith('169.254.')) add('bind', 'Use a LAN address, not a link-local one.')
    else if (!f.allowPublic && !isPrivate(bind)) {
      add('bind', `${bind} is not a private address. Use a private LAN address, or tick Allow public addresses.`)
    }
  } else if (f.enabled) {
    add('bind', 'Enter the LAN address StackHull should listen on.')
  }
  const text = f.port.trim()
  const port = Number(text)
  if (!/^\d+$/.test(text) || port < PORT_MIN || port > PORT_MAX) add('port', `Enter a port from ${PORT_MIN} to ${PORT_MAX}.`)
  if (f.enabled && f.allow.length === 0) add('allow', 'Add at least one edge address.')
  if (bind && f.allow.includes(bind)) add('allow', "The listener's own address cannot be an edge.")
  const open = f.allowPublic ? [] : f.allow.filter((a) => !isPrivate(a))
  if (open.length > 0) {
    add('allow', `${open.join(', ')} ${open.length === 1 ? 'is' : 'are'} not private. Use private edge addresses, or tick Allow public addresses.`)
  }
  if (Object.keys(problems).length > 0) return { problems }
  return { body: { enabled: f.enabled, bind: bind || null, port, allow: f.allow, allow_public: f.allowPublic } }
}

/** Which field a server message is about, and the message without its `remote_access.<field>:` lead-in. */
function place(raw: string, loc: string): [Part, string] {
  const text = raw.replace(/^Value error, /, '').replace(/^edge\.remote_access: /, '')
  const named = /^(?:remote_access\.)?(bind|allow|port)\b[^:]*:\s*([\s\S]*)$/.exec(text)
  if (named) return [named[1] as Part, named[2]]
  const where = loc.split('.').find((s) => s === 'bind' || s === 'allow' || s === 'port')
  if (where) return [where as Part, text]
  if (/^port \d+ /.test(text)) return ['port', text]
  if (/^edge address /.test(text)) return ['allow', text]
  if (/^\d+\.\d+\.\d+\.\d+ /.test(text)) return ['bind', text]
  return ['general', text]
}

/** The API's refusal of a save, sorted by the field each message is about. Empty when it sent none. */
function refused(failure: unknown): Problems {
  const out: Problems = {}
  const put = (part: Part, message: string) => {
    const list = (out[part] ??= [])
    if (!list.includes(message)) list.push(message)
  }
  for (const [loc, messages] of Object.entries(fieldErrors(failure))) {
    for (const m of messages) put(...place(m, loc))
  }
  if (Object.keys(out).length === 0 && failure instanceof ApiError && failure.code === 'validation_error') {
    const [part, message] = place(failure.message, '')
    if (part !== 'general') put(part, message)
  }
  return out
}

/**
 * Settings → Domain & certs: the built-in remote access listener (`edge.remote_access`). StackHull listens on one LAN
 * address and serves the panel to the edge addresses it is told, for a site reached through another site's edge. The
 * form is saved together as one `PUT /api/settings/edge`; the client asks for the password again on its own when the
 * last sign-in is too old, and a cancelled prompt is shown as the failure it is. The status is read apart, from the
 * running listener, so it shows what is true now and not what was typed.
 */
export function RemoteAccess() {
  const status = useApi<Status>('/api/edge/remote-access', { focusRefresh: true })
  const edge = useApi<Edge>('/api/settings/edge')
  if (!status.data) return status.error ? <p role="alert">{status.error}</p> : <p>Loading...</p>
  const locked = (edge.data?.read_only ?? []).includes('remote_access')
  const reason = edge.data?.read_only_reasons?.remote_access ?? 'This setting cannot change now.'
  return (
    <Editor status={status.data} statusError={status.error} checking={status.fetching} locked={locked} reason={reason}
      onRecheck={status.reload} />
  )
}

function Editor({ status, statusError, checking, locked, reason, onRecheck }: {
  status: Status
  statusError?: string
  checking: boolean
  locked: boolean
  reason: string
  onRecheck: () => void
}) {
  const [saved, setSaved] = useState(() => formOf(status, status.suggested_bind))
  const [form, setForm] = useState(saved)
  const [draft, setDraft] = useState('')
  const [local, setLocal] = useState<Problems>({})
  const [addProblem, setAddProblem] = useState<string | null>(null)
  const [done, setDone] = useState(false)
  const { error, failure, pending, run } = useAction()
  const id = useId()
  const dirty = JSON.stringify(form) !== JSON.stringify(saved) || draft.trim() !== ''

  const edit = (next: Partial<Form>) => {
    setForm({ ...form, ...next })
    setLocal({})
    setDone(false)
  }

  /** The list with the typed entry added, or null (and the reason shown) when the entry cannot join it. */
  function withDraft(): string[] | null {
    if (!draft.trim()) return form.allow
    const r = checkUnicastV4(draft)
    if ('error' in r) return fail(r.error)
    if (form.allow.includes(r.value)) return fail(`${r.value} is already in the list.`)
    if (form.allow.length >= MAX_ALLOW) return fail(`At most ${MAX_ALLOW} entries.`)
    return [...form.allow, r.value]
  }
  function fail(message: string): null {
    setAddProblem(message)
    return null
  }

  function add() {
    setDone(false)
    if (!draft.trim()) {
      const r = checkUnicastV4('') // nothing typed: the same "what to enter" message as a wrong entry
      setAddProblem('error' in r ? r.error : null)
      return
    }
    const next = withDraft()
    if (!next) return
    setForm({ ...form, allow: next })
    setDraft('')
    setAddProblem(null)
    setLocal({})
  }

  const save = () =>
    run(async () => {
      setDone(false)
      const allow = withDraft()
      if (!allow) return
      setAddProblem(null)
      const checked = check({ ...form, allow })
      if ('problems' in checked) {
        setForm({ ...form, allow })
        setDraft('')
        setLocal(checked.problems)
        return
      }
      setLocal({})
      const r = await api<Edge | undefined>('/api/settings/edge', { method: 'PUT', body: { remote_access: checked.body } })
      const stored = formOf(r?.values?.remote_access ?? checked.body, status.suggested_bind)
      setSaved(stored)
      setForm(stored)
      setDraft('')
      setDone(true)
      onRecheck()
    })

  const server = refused(failure)
  const show = (part: Part): string | undefined => {
    const all = [...(local[part] ?? []), ...(server[part] ?? [])]
    return all.length > 0 ? all.join(' ') : undefined
  }
  const general = [...(local.general ?? []), ...(server.general ?? [])]
  const generalAlerts = general.length > 0 ? general : error && Object.keys(server).length === 0 ? [error] : []
  const bindHelp = status.bind || !status.suggested_bind
    ? "A LAN address of this host, the one the edge site's proxy connects to."
    : "A LAN address of this host. Filled in from this host's main network address; change it if the edge reaches another one."
  const warnId = `${id}-public`
  const allowId = `${id}-allow`
  const allowProblem = show('allow') ?? addProblem ?? undefined
  const hasHints = status.route_hints.length > 0

  return (
    <form className="stack" onSubmit={(e) => { e.preventDefault(); void save() }}>
      <p className="muted">
        Lets another site's edge reach this panel over your network. StackHull listens on one LAN address and serves the
        panel to the edge addresses you list, and to no one else. Use it for a site that has no domain of its own.
      </p>
      {locked && <p className="muted" role="note">{reason}</p>}

      <div className="remote-status">
        <span className="remote-state" aria-live="polite">
          {!status.enabled && <Badge dot>Off</Badge>}
          {status.enabled && status.bound && <Badge tone="ok" dot>{`Listening on ${status.bind}:${status.port}`}</Badge>}
          {status.enabled && !status.bound && <Badge tone="warn" dot>Not listening</Badge>}
          {status.enabled && !status.bound && status.error && <span className="muted">{status.error}</span>}
        </span>
        <Button size="sm" busy={checking} onClick={onRecheck}>Check again</Button>
      </div>
      {statusError && <p role="alert">{statusError}</p>}

      <Toggle label="Enable remote access" checked={form.enabled} disabled={locked}
        onChange={(e) => edit({ enabled: e.target.checked })} />
      <Field label="Listen address" id={`${id}-bind`} help={bindHelp} error={show('bind')}>
        <Input value={form.bind} placeholder="192.168.1.20" disabled={locked} autoComplete="off" spellCheck={false}
          onChange={(e) => edit({ bind: e.target.value })} />
      </Field>
      <Field label="Port" id={`${id}-port`} error={show('port')}
        help="Use 1024 or higher. It cannot be the panel's own port or an edge port.">
        <Input value={form.port} inputMode="numeric" disabled={locked} autoComplete="off"
          onChange={(e) => edit({ port: e.target.value })} />
      </Field>

      <div className="stack">
        <p id={`${allowId}-help`} className="field-help">
          Edge addresses: the machines allowed to connect. Anything on one of them is trusted as the edge proxy, so list
          dedicated edge hosts only. Every other address is dropped.
        </p>
        <ul className="compact-rows" aria-label="Allowed edge addresses">
          {form.allow.length === 0 && <li className="muted">No edge address is set.</li>}
          {form.allow.map((x) => (
            <li key={x}>
              <span className="row-name row-detail">{x}</span>
              <Button size="sm" variant="ghost" aria-label={`Remove ${x}`} disabled={locked}
                onClick={() => { edit({ allow: form.allow.filter((i) => i !== x) }); setAddProblem(null) }}>
                Remove
              </Button>
            </li>
          ))}
        </ul>
        <div className="add-row">
          <label htmlFor={`${allowId}-new`}>New edge address</label>
          <Input id={`${allowId}-new`} value={draft} placeholder="192.168.1.1" disabled={locked} invalid={Boolean(allowProblem)}
            autoComplete="off" spellCheck={false}
            aria-describedby={allowProblem ? `${allowId}-help ${allowId}-problem` : `${allowId}-help`}
            onChange={(e) => { setDraft(e.target.value); setAddProblem(null); setDone(false) }}
            onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); add() } }} />
          <Button size="sm" aria-label="Add edge address" disabled={locked} onClick={add}>Add</Button>
        </div>
        {allowProblem && <p className="field-error" id={`${allowId}-problem`} role="alert">{allowProblem}</p>}
      </div>

      <div className="stack">
        <label>
          <input type="checkbox" checked={form.allowPublic} disabled={locked} aria-describedby={warnId}
            onChange={(e) => edit({ allowPublic: e.target.checked })} />
          Allow public addresses
        </label>
        <p className="field-help" id={warnId}>
          Only for a listen address or edge that is not on a private network. The hop from the edge to StackHull is
          plain HTTP, so anyone on the path can read it. Prefer a private network or a VPN.
        </p>
      </div>

      {generalAlerts.map((m) => <p key={m} role="alert">{m}</p>)}
      <div className="save-bar">
        {done && <p role="status">Saved.</p>}
        <Button type="submit" variant="primary" busy={pending} disabled={locked || !dirty}>Save remote access</Button>
      </div>

      <div className="stack">
        <h3>Names served</h3>
        {status.hosts.length > 0 ? (
          <p className="muted">
            {'The panel answers on '}
            {status.hosts.map((h, i) => <span key={h}>{i > 0 && ', '}<code>{h}</code></span>)}
            {' through this listener. To serve more names, add them in Panel hosts above.'}
          </p>
        ) : (
          <p className="muted">No panel host name is set yet. Set a domain above, or add a name in Panel hosts.</p>
        )}
      </div>

      <div className="stack">
        <h3>On the edge site</h3>
        {status.enabled && hasHints ? (
          <>
            <p className="muted">Run this on the site whose edge forwards to this one. Its domain must match the name it serves.</p>
            <ul className="remote-commands" aria-label="Commands to run on the edge site">
              {status.route_hints.map((line) => (
                <li key={line}>
                  <code>{line}</code>
                  <CopyButton text={line} label={`Copy command: ${line}`} />
                </li>
              ))}
            </ul>
            {status.route_hints.some((l) => l.includes('<')) && (
              <p className="muted">Replace the parts in angle brackets before you run it.</p>
            )}
          </>
        ) : (
          <p className="muted">Turn remote access on and save to get the command to run on the edge site.</p>
        )}
      </div>
    </form>
  )
}
