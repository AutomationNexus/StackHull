import { ApiError, type Schemas } from '../../api/client'
import { fieldErrors } from '../../pages/apps/fields/model'
import { checkUnicastV4 } from './addresses'

type Stored = Schemas['RemoteAccessSettings']

/** What the form edits, as typed. `bind` and `port` stay text until Save checks them. */
export interface RemoteForm {
  enabled: boolean
  bind: string
  port: string
  allow: string[]
  allow_public: boolean
}

export type Part = 'bind' | 'port' | 'allow' | 'general'
export type Problems = Partial<Record<Part, string[]>>

/** The port range the API accepts. */
const PORT_MIN = 1024
const PORT_MAX = 65535

/** RFC 1918 and the RFC 6598 shared space: what the API accepts without `allow_public`. */
function isPrivate(ip: string): boolean {
  const [a, b] = ip.split('.').map(Number)
  return a === 10 || (a === 172 && b >= 16 && b <= 31) || (a === 192 && b === 168) || (a === 100 && b >= 64 && b <= 127)
}

export function formOf(s: Pick<Stored, 'enabled' | 'port' | 'allow_public'> & { bind?: string | null; allow?: string[] }, suggested?: string | null): RemoteForm {
  return { enabled: s.enabled, bind: s.bind ?? suggested ?? '', port: String(s.port), allow: s.allow ?? [], allow_public: s.allow_public }
}

/** The body of the save, or what is wrong with the form. The API checks all of it again and is the authority. */
export function check(f: RemoteForm): { body: Stored } | { problems: Problems } {
  const problems: Problems = {}
  const add = (part: Part, message: string) => { (problems[part] ??= []).push(message) }
  const bind = f.bind.trim()
  if (bind) {
    const r = checkUnicastV4(bind)
    if ('error' in r) add('bind', r.error)
    else if (bind.startsWith('169.254.')) add('bind', 'Use a LAN address, not a link-local one.')
    else if (!f.allow_public && !isPrivate(bind)) {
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
  const open = f.allow_public ? [] : f.allow.filter((a) => !isPrivate(a))
  if (open.length > 0) {
    add('allow', `${open.join(', ')} ${open.length === 1 ? 'is' : 'are'} not private. Use private edge addresses, or tick Allow public addresses.`)
  }
  if (Object.keys(problems).length > 0) return { problems }
  return { body: { enabled: f.enabled, bind: bind || null, port, allow: f.allow, allow_public: f.allow_public } }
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
export function refused(failure: unknown): Problems {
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

/** The problems as one message per form field; a message about no field in particular is left out. */
export function byField(problems: Problems): Partial<Record<Exclude<Part, 'general'>, string>> {
  return Object.fromEntries(Object.entries(problems).filter(([part]) => part !== 'general').map(([part, all]) => [part, all.join(' ')]))
}
