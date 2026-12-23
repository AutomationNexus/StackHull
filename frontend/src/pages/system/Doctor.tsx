/* System → Doctor: `POST /api/system/doctor`, with what needs a look first. Failures and then warnings are one list,
   notes follow, and the checks that passed are folded per group. Every key renders through the same row, nothing is
   special-cased per key except the drift check's structured app list. A hint that is a `hull …` command is text to
   copy, never a button. */
import { useEffect, useState } from 'react'
import { Link } from 'react-router'
import { post, safeNext, type Schemas } from '../../api/client'
import { Badge, type Tone } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { Disclosure } from '../../components/ui/Disclosure'
import { EmptyState } from '../../components/ui/EmptyState'
import { PageHeader } from '../../components/ui/PageHeader'
import { Panel } from '../../components/ui/Panel'

type Check = Schemas['CheckOut']

const TONE: Record<Check['status'], Tone> = { ok: 'ok', info: 'info', warn: 'warn', fail: 'fail' }
const WORD: Record<Check['status'], string> = { ok: 'Passed', info: 'Note', warn: 'Warning', fail: 'Failed' }

/** A hint that is a `hull ...` command is shown as text to copy, never as a button. */
const isCommand = (hint: string) => /^hull [a-z]/.test(hint)

/** A server-supplied "fix it" target passes the same gate as any other address: a plain in-app path, or none. */
const fixTo = (c: Check) => (typeof c.link === 'string' && safeNext(c.link) === c.link ? c.link : null)

/** The apps with drift, from the check's structured data (never parsed from the summary). */
const driftApps = (c: Check): string[] => Object.keys((c.data.apps as Record<string, string[]> | undefined) ?? {}).sort()

const prefixOf = (c: Check) => c.id.split('.')[0]
/** Panel titles for the known check-id prefixes; an unknown prefix falls back to its id with a capital. */
const GROUP_LABEL: Record<string, string> = {
  os: 'OS', net: 'Network', dns: 'DNS', vpn: 'VPN', auth: 'Auth', apps: 'Apps', docker: 'Docker',
  ipv6: 'IPv6', backups: 'Backups', backup: 'Backups', storage: 'Storage', certs: 'Certificates',
  updates: 'Updates', stats: 'Stats', config: 'Config', security: 'Security',
}
const groupLabel = (prefix: string) => GROUP_LABEL[prefix] ?? prefix.charAt(0).toUpperCase() + prefix.slice(1)

/** One check: what it found, what to do about it, and its id for a search or a bug report. */
function CheckRow({ check: c }: { check: Check }) {
  const problem = c.status === 'warn' || c.status === 'fail'
  const to = fixTo(c)
  return (
    <li className="doctor-check" data-status={c.status}>
      {c.status !== 'ok' && <Badge tone={TONE[c.status] ?? 'info'} dot>{WORD[c.status] ?? c.status}</Badge>}
      <div className="doctor-text">
        <p className="doctor-msg">
          {c.summary}
          {c.id === 'apps.drift' && driftApps(c).map((a) => <span key={a}> <Link to={`/apps/${a}`}>{a}</Link></span>)}
        </p>
        {problem && c.hint && (
          <p className="doctor-hint">{isCommand(c.hint) ? <>Run: <code>{c.hint}</code></> : c.hint}</p>
        )}
        <p className="doctor-id">{c.status !== 'ok' && `${groupLabel(prefixOf(c))} · `}<code>{c.id}</code></p>
      </div>
      {to && <Link className="btn" to={to}>Fix it</Link>}
    </li>
  )
}

const Checks = ({ rows, label }: { rows: Check[]; label: string }) => (
  <ul className="doctor-checks" aria-label={label}>{rows.map((c) => <CheckRow key={c.id} check={c} />)}</ul>
)

/** Run `POST /api/system/doctor` and show every check once: problems, notes, then what passed. */
export function Doctor() {
  const [doc, setDoc] = useState<Schemas['Doctor'] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [tick, setTick] = useState(0)
  const [pending, setPending] = useState(0) // the tick whose answer has not arrived yet
  useEffect(() => {
    let live = true
    post<Schemas['Doctor']>('/api/system/doctor')
      .then((d) => live && (setDoc(d), setError(null)))
      .catch((e: Error) => live && setError(e.message))
      .finally(() => live && setPending(tick + 1))
    return () => {
      live = false
    }
  }, [tick])
  const busy = pending <= tick
  const checks = doc?.checks ?? []
  // The server's order is kept inside each status; an unknown status from a newer server is a note, never dropped.
  const problems = [...checks.filter((c) => c.status === 'fail'), ...checks.filter((c) => c.status === 'warn')]
  const passed = checks.filter((c) => c.status === 'ok')
  const notes = checks.filter((c) => !problems.includes(c) && c.status !== 'ok')
  const groups = new Map<string, Check[]>()
  for (const c of passed) groups.set(groupLabel(prefixOf(c)), [...(groups.get(groupLabel(prefixOf(c))) ?? []), c])
  return (
    <div className="stack system-ops">
      <PageHeader
        title="Doctor"
        summary={doc ? `${doc.checks.length} checks: ${doc.summary.ok} ok, ${doc.summary.info ? `${doc.summary.info} info, ` : ''}${doc.summary.warn} warn, ${doc.summary.fail} fail` : 'Checks the host and the install.'}
        actions={<Button busy={busy} onClick={() => setTick((t) => t + 1)}>Run again</Button>}
      />
      {error && <p role="alert">{error}</p>}
      {!doc && !error && <Panel title="Checks" loading>{null}</Panel>}
      {doc && (
        <Panel title={problems.length ? `Needs a look (${problems.length})` : 'Needs a look'}>
          {problems.length > 0
            ? <Checks rows={problems} label="Failures and warnings" />
            : <EmptyState title="Nothing needs a look.">No check failed or gave a warning.</EmptyState>}
        </Panel>
      )}
      {notes.length > 0 && <Panel title={`Good to know (${notes.length})`}><Checks rows={notes} label="Notes" /></Panel>}
      {groups.size > 0 && (
        <Panel title={`Passed (${passed.length})`}>
          {[...groups].map(([label, rows]) => (
            <Disclosure key={label} title={label} summary={`${rows.length} passed`}><Checks rows={rows} label={label} /></Disclosure>
          ))}
        </Panel>
      )}
    </div>
  )
}
