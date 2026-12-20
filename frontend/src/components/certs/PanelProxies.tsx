import { useId, useState } from 'react'
import { api, type Schemas } from '../../api/client'
import { useAction } from '../../api/useAction'
import { useApi } from '../../api/useApi'
import { fieldErrors } from '../../pages/apps/fields/model'
import { Button } from '../ui/Button'
import { Input } from '../ui/Field'

type Edge = Schemas['EdgeSettingsResponse']
type Checked = { value: string } | { error: string }

/** The API's own bound for `edge.panel_proxies` and `edge.panel_hosts`. */
const MAX_ENTRIES = 16

const OCTET = '(?:25[0-5]|2[0-4]\\d|1\\d\\d|[1-9]?\\d)'
const IPV4 = new RegExp(`^${OCTET}(?:\\.${OCTET}){3}$`)
// The API's own host name rule: at most 253 characters, labels of 1-63 letters, digits and inner hyphens.
const HOSTNAME = /^(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*$/

/** One panel list: what the field is called, the help beside it and how a typed entry is normalised. */
interface Kind {
  field: 'panel_proxies' | 'panel_hosts'
  noun: string
  title: string
  placeholder: string
  help: string
  check: (raw: string) => Checked
}

/** A unicast IPv4 address the panel could see as a peer: not loopback, `0.0.0.0/8`, multicast or reserved. */
function checkProxy(raw: string): Checked {
  const value = raw.trim()
  if (!IPV4.test(value)) return { error: 'Enter an IPv4 address such as 192.168.1.20.' }
  const first = Number(value.split('.')[0])
  if (first === 0 || first === 127 || first >= 224) {
    return { error: 'Use a unicast address: not loopback, 0.0.0.0/8, multicast or reserved.' }
  }
  return { value }
}

/** A fully qualified host name, lower-cased and without a trailing dot, as the API stores it. */
function checkHost(raw: string): Checked {
  const value = raw.trim().toLowerCase().replace(/\.$/, '')
  if (!value.includes('.') || !HOSTNAME.test(value)) {
    return { error: 'Enter a fully qualified host name such as panel.example.com.' }
  }
  return { value }
}

const PROXIES: Kind = {
  field: 'panel_proxies',
  noun: 'panel proxy',
  title: 'Panel proxies',
  placeholder: '192.168.1.20',
  help: "Addresses of the proxies that forward this panel from another machine's edge. List the address shown in the doctor warning or in the panel's 'bridge request refused … from <address>' log line. Only add addresses you control.",
  check: checkProxy,
}

const HOSTS: Kind = {
  field: 'panel_hosts',
  noun: 'panel host',
  title: 'Panel hosts',
  placeholder: 'panel.example.com',
  help: 'Extra fully qualified host names the panel answers on when a reverse proxy forwards them. Pair each with the proxy address in Panel proxies.',
  check: checkHost,
}

/** The API's messages for a refused save, without pydantic's `Value error, ` prefix; empty when it sent none. */
function refusals(failure: unknown): string[] {
  const all = Object.values(fieldErrors(failure)).flat().map((m) => m.replace(/^Value error, /, ''))
  return [...new Set(all)]
}

/**
 * Settings → Domain & certs: the addresses of the reverse proxies whose forwarded headers the panel believes
 * (`edge.panel_proxies`, IPv4 only). Entries are added and removed in the list and saved together as one partial PUT.
 */
export function PanelProxies() {
  return <PanelList kind={PROXIES} />
}

/** Settings → Domain & certs: the extra host names the panel answers on behind a proxy (`edge.panel_hosts`). */
export function PanelHosts() {
  return <PanelList kind={HOSTS} />
}

function PanelList({ kind }: { kind: Kind }) {
  const edge = useApi<Edge>('/api/settings/edge')
  if (edge.error) return <p role="alert">{edge.error}</p>
  if (!edge.data) return <p>Loading...</p>
  const locked = (edge.data.read_only ?? []).includes(kind.field)
  const reason = edge.data.read_only_reasons?.[kind.field] ?? 'This setting cannot change now.'
  return <Editor kind={kind} initial={edge.data.values[kind.field] ?? []} locked={locked} reason={reason} />
}

function Editor({ kind, initial, locked, reason }: { kind: Kind; initial: string[]; locked: boolean; reason: string }) {
  const [saved, setSaved] = useState(initial)
  const [items, setItems] = useState(initial)
  const [draft, setDraft] = useState('')
  const [problem, setProblem] = useState<string | null>(null)
  const [done, setDone] = useState(false)
  const { error, failure, pending, run } = useAction()
  const id = useId()
  const describedBy = problem ? `${id}-help ${id}-problem` : `${id}-help`
  const dirty = items.length !== saved.length || items.some((x, i) => x !== saved[i])

  /** The list with the typed entry added, or null (and the reason shown) when the entry cannot join it. */
  function withDraft(): string[] | null {
    if (!draft.trim()) return items
    const r = kind.check(draft)
    if ('error' in r) {
      setProblem(r.error)
      return null
    }
    if (items.includes(r.value)) {
      setProblem(`${r.value} is already in the list.`)
      return null
    }
    if (items.length >= MAX_ENTRIES) {
      setProblem(`At most ${MAX_ENTRIES} entries.`)
      return null
    }
    return [...items, r.value]
  }

  function add() {
    setDone(false)
    if (!draft.trim()) {
      const r = kind.check('') // nothing typed: the same "what to enter" message as a wrong entry
      setProblem('error' in r ? r.error : null)
      return
    }
    const next = withDraft()
    if (!next) return
    setItems(next)
    setDraft('')
    setProblem(null)
  }

  const save = () =>
    run(async () => {
      setDone(false)
      const next = withDraft()
      if (!next) return
      setProblem(null)
      const r = await api<Edge | undefined>('/api/settings/edge', { method: 'PUT', body: { [kind.field]: next } })
      const stored = r?.values?.[kind.field] ?? next
      setSaved(stored)
      setItems(stored)
      setDraft('')
      setDone(true)
    })

  const shown = refusals(failure)
  return (
    <form className="stack" onSubmit={(e) => { e.preventDefault(); void save() }}>
      <p className="muted" id={`${id}-help`}>{kind.help}</p>
      {locked && <p className="muted" role="note">{reason}</p>}
      <ul className="compact-rows" aria-label={kind.title}>
        {items.length === 0 && <li className="muted">{`No ${kind.noun} is set.`}</li>}
        {items.map((x) => (
          <li key={x}>
            <span className="row-name row-detail">{x}</span>
            <Button size="sm" variant="ghost" aria-label={`Remove ${x}`} disabled={locked}
              onClick={() => { setItems(items.filter((i) => i !== x)); setProblem(null); setDone(false) }}>
              Remove
            </Button>
          </li>
        ))}
      </ul>
      <div className="add-row">
        <label htmlFor={`${id}-new`}>{`New ${kind.noun}`}</label>
        <Input id={`${id}-new`} value={draft} placeholder={kind.placeholder} disabled={locked} invalid={Boolean(problem)}
          autoComplete="off" spellCheck={false} aria-describedby={describedBy}
          onChange={(e) => { setDraft(e.target.value); setProblem(null); setDone(false) }}
          onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); add() } }} />
        <Button size="sm" aria-label={`Add ${kind.noun}`} disabled={locked} onClick={add}>Add</Button>
      </div>
      {problem && <p className="field-error" id={`${id}-problem`} role="alert">{problem}</p>}
      {shown.map((m) => <p key={m} role="alert">{m}</p>)}
      {error && shown.length === 0 && <p role="alert">{error}</p>}
      <div className="save-bar">
        {done && <p role="status">Saved.</p>}
        <Button type="submit" variant="primary" busy={pending} disabled={locked || (!dirty && !draft.trim())}>
          {`Save ${kind.title.toLowerCase()}`}
        </Button>
      </div>
    </form>
  )
}
