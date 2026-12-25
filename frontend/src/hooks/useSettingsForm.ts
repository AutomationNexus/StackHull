import { useEffect, useRef, useState, type FormEvent } from 'react'
import { describeError, fieldMessage } from '../api/client'
import { reveal } from '../lib/reveal'

type Key<T> = keyof T & string

export interface SettingsSection<T> {
  /** Also the DOM id of the section (`<Panel {...form.section(id)}>`): a failed save scrolls there. */
  id: string
  /** Names the section in the messages: "Could not save Network". */
  label: string
  /** The values this section saves. Every key belongs to one section. */
  keys: readonly Key<T>[]
  /** Keys the server never sends back, such as a password: once saved, the field is empty again (its saved value). */
  writeOnly?: readonly Key<T>[]
  /**
   * One API call. Gets all values and the keys of this section that changed. What it resolves with replaces the saved
   * values: return the server's own reading when it may differ from what was sent, never a key that was not sent.
   */
  save: (values: T, changed: Key<T>[]) => Promise<Partial<T> | void>
  /** What saving does beyond storing: "Restarts Traefik." Shown in the save bar while the section has edits. */
  consequence?: string | ((changed: Key<T>[]) => string | undefined)
  /** Messages per field from a refused save. Default: the 422 detail, matched on the key's own name. */
  fieldErrors?: (error: unknown) => Partial<Record<Key<T>, string>>
}

export type SettingsStatus = 'idle' | 'saving' | 'saved' | 'failed' | 'invalid'

type Failure<T> = { section: string; text: string; fields: Partial<Record<Key<T>, string>> }

/** Settings are plain JSON: equal means the same content, whatever the order of an object's keys. */
export function sameValue(a: unknown, b: unknown): boolean {
  if (Object.is(a, b)) return true
  if (typeof a !== 'object' || typeof b !== 'object' || a === null || b === null) return false
  if (Array.isArray(a) !== Array.isArray(b)) return false
  const [ka, kb] = [Object.keys(a), Object.keys(b)]
  return ka.length === kb.length && ka.every((k) => k in b && sameValue((a as Record<string, unknown>)[k], (b as Record<string, unknown>)[k]))
}

function without<R extends object>(from: R, drop: (key: string) => boolean): R {
  return Object.fromEntries(Object.entries(from).filter(([k]) => !drop(k))) as R
}

const list = (names: string[]) => names.length < 2 ? names.join('') : `${names.slice(0, -1).join(', ')} and ${names.at(-1)}`

/**
 * The state behind one save bar: what was changed on this page, saved with one press.
 *
 * `saved` is what the server has. The sections are saved in the order given, one after the other, and the first
 * failure stops the run: what was saved stays saved, the failed section and the ones after it keep their edits and
 * are named. Edits made while a save runs are kept. Mount the component that calls this when the data is there.
 *
 * Pass the query's own `saved` object, not one built on every render: a new object counts as a reload, and the values
 * this form saved itself are shown only until the first reload after the save.
 */
export function useSettingsForm<T extends object>({ saved, sections, defaults, validate, hidden, onSaved }: {
  saved: T
  sections: readonly SettingsSection<T>[]
  /** Values a setting can be put back to; a key that is missing here gets no reset button. */
  defaults?: Partial<T>
  /** Messages per field; only fields of sections with edits stop a save. */
  validate?: (values: T) => Partial<Record<Key<T>, string>>
  /** Keys whose fields are not on the page for these values. Their edits are kept, but not counted, checked or sent. */
  hidden?: (values: T) => readonly Key<T>[]
  /** After at least one section was saved, also when a later one failed: reload the page's data here. */
  onSaved?: (sections: string[]) => void
}) {
  const [edits, setEdits] = useState<Partial<T>>({})
  // What this form saved itself, on top of the page's data as it was then (`at`). The next reload is the truth, also
  // where the server kept or restored the old value.
  const [own, setOwn] = useState<{ at: T; values: Partial<T> }>({ at: saved, values: {} })
  const [status, setStatus] = useState<SettingsStatus>('idle')
  const [message, setMessage] = useState('')
  const [failure, setFailure] = useState<Failure<T> | null>(null)
  // Counts the saves that stopped. Correcting a field changes `failure` too, and must not take the reader away again.
  const [stops, setStops] = useState(0)
  const stoppedAt = useRef('')
  const running = useRef(false)
  const latest = useRef(saved)
  useEffect(() => { latest.current = saved })

  const base = { ...saved, ...(own.at === saved ? own.values : {}) } as T
  const values = { ...base, ...edits } as T
  const changed = (key: Key<T>) => key in edits && !sameValue(edits[key], base[key])
  const away = hidden?.(values) ?? []
  const changedIn = (s: SettingsSection<T>) => s.keys.filter((k) => changed(k) && !away.includes(k))
  const dirtySections = sections.filter((s) => changedIn(s).length > 0)
  const count = sections.reduce((n, s) => n + changedIn(s).length, 0)
  const unsaved = sections.reduce((n, s) => n + s.keys.filter(changed).length, 0)

  // An edit that was undone by hand is no edit: kept, it would come back when somebody else changes the setting. While
  // a save runs it stays, because `base` is about to become the value that was sent.
  if (status !== 'saving') {
    const undone = (k: string) => sameValue(edits[k as Key<T>], base[k as Key<T>])
    if (Object.keys(edits).some(undone)) setEdits(without(edits, undone))
    if (failure && !dirtySections.some((s) => s.id === failure.section)) {
      setFailure(null)
      setMessage('')
      setStatus('idle')
    }
  }

  useEffect(() => { if (stops > 0) reveal(stoppedAt.current) }, [stops])

  function set<K extends Key<T>>(key: K, value: T[K]) {
    setEdits((e) => ({ ...e, [key]: value }))
    if (status === 'saved') setStatus('idle')
    if (failure?.fields[key] !== undefined) setFailure({ ...failure, fields: without(failure.fields, (k) => k === key) })
  }

  function discard() {
    setEdits({})
    setFailure(null)
    setMessage('')
    setStatus('idle')
  }

  function stop(kind: 'failed' | 'invalid', at: SettingsSection<T>, text: string, fields: Failure<T>['fields'], line: string) {
    setStatus(kind)
    setMessage(line)
    setFailure({ section: at.id, text, fields })
    stoppedAt.current = at.id
    setStops((n) => n + 1)
  }

  /** True when everything that was changed is saved. */
  async function save(): Promise<boolean> {
    if (running.current || dirtySections.length === 0) return false
    const sent = values
    const todo = dirtySections.map((s) => ({ section: s, keys: changedIn(s) }))
    const wrong: Partial<Record<Key<T>, string>> = without(validate?.(sent) ?? {}, (k) => (away as readonly string[]).includes(k))
    const bad = todo.find(({ section }) => section.keys.some((k) => wrong[k]))
    if (bad) {
      const inTodo = new Set<string>(todo.flatMap(({ section }) => [...section.keys]))
      stop('invalid', bad.section, '', without(wrong, (k) => !inTodo.has(k)), `Check ${bad.section.label}: a value there can't be saved.`)
      return false
    }
    running.current = true
    setStatus('saving')
    setMessage('')
    setFailure(null)
    const done: string[] = []
    try {
      for (const { section, keys } of todo) {
        try {
          const back = await section.save(sent, keys)
          const now = without({ ...Object.fromEntries(keys.map((k) => [k, sent[k]])), ...back } as Partial<T>,
            (k) => section.writeOnly?.includes(k as Key<T>) ?? false)
          const at = latest.current
          setOwn((o) => ({ at, values: { ...(o.at === at ? o.values : {}), ...now } }))
          setEdits((e) => without(e, (k) => (keys as string[]).includes(k) && sameValue(e[k as Key<T>], sent[k as Key<T>])))
          done.push(section.label)
        } catch (e) {
          const text = describeError(e)
          const fields = section.fieldErrors?.(e)
            ?? Object.fromEntries(section.keys.flatMap((k) => { const m = fieldMessage(e, k); return m ? [[k, m]] : [] })) as Failure<T>['fields']
          const rest = todo.slice(done.length + 1).map((t) => t.section.label)
          stop('failed', section, text, fields, [
            done.length > 0 && `Saved ${list(done)}.`,
            `Could not save ${section.label}: ${text}${/[.!?)]$/.test(text) ? '' : '.'}`,
            rest.length > 0 && `Not tried: ${list(rest)}.`,
          ].filter(Boolean).join(' '))
          return false
        }
      }
      setStatus('saved')
      setMessage('Saved.')
      return true
    } finally {
      running.current = false
      if (done.length > 0) onSaved?.(done)
    }
  }

  return {
    /** What the fields show: the saved values with the edits on top. */
    values,
    set,
    /** Back to the default (not to the saved value: that is `discard`). */
    reset: (key: Key<T>) => { if (defaults && key in defaults) set(key, defaults[key] as T[Key<T>]) },
    changed,
    /** Props for a SettingRow: the changed marker, the reset button and this field's error. */
    row: (key: Key<T>) => {
      const known = defaults !== undefined && key in defaults
      return {
        changed: changed(key),
        error: failure?.fields[key],
        isDefault: known ? sameValue(values[key], defaults[key]) : undefined,
        onReset: known ? () => set(key, defaults[key] as T[Key<T>]) : undefined,
      }
    },
    /** Props for the section's Panel: its id, and why it was not saved. */
    section: (id: string) => ({ id, error: failure?.section === id && failure.text ? failure.text : undefined }),
    count,
    dirty: count > 0,
    /** Like `count`, with the edits of hidden fields: what leaving the page would lose. */
    unsaved,
    discard,
    save,
    /** For `<form onSubmit>`; SettingsForm does this. */
    submit: (e: FormEvent) => { e.preventDefault(); void save() },
    status,
    message,
    /** The section the last save stopped at. */
    failed: failure?.section ?? null,
    /** What saving will do, one sentence per section with edits. */
    consequence: [...new Set(dirtySections.map((s) => typeof s.consequence === 'function' ? s.consequence(changedIn(s)) : s.consequence))]
      .filter(Boolean).join(' '),
  }
}

/** The part of the form the save bar needs, whatever the page's own values are. */
export type SettingsFormState = Pick<ReturnType<typeof useSettingsForm<object>>, 'count' | 'dirty' | 'unsaved' | 'discard' | 'save' | 'submit' | 'status' | 'message' | 'consequence'>
