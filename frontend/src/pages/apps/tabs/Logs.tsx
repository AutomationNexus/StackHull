import type { Schemas } from '../../../api/client'
import { LogView } from '../../../components/ui/LogView'
import { Button } from '../../../components/ui/Button'
import { Input, Select } from '../../../components/ui/Field'
import { Toolbar } from '../../../components/ui/Toolbar'
import { useLogStream } from '../../../hooks/useLogStream'
import { utcStamp } from '../../../lib/download'
import { MAX_LINES, SINCE, TAILS, streamQuery, whyClosed } from '../../../lib/logs'
import { ContainerPicker } from '../ContainerPicker'
import { containerKeys } from '../containers'
import { useId, useState } from 'react'

export { MAX_LINES } // the tab's tests (and anything else that sizes a log pane) read the cap from here

const GREP_MAX = 200 // the API's own bound on the filter

/** One stream; the parent re-keys it per control that shapes its address, so a switch starts from an empty log. */
function Stream({ id, container, query, paused }: { id: string; container: string; query: string; paused: boolean }) {
  const base = `/api/apps/${id}/logs?container=${encodeURIComponent(container)}`
  const { lines, dropped, ended, problem, reconnecting } = useLogStream(`${base}${query}`, {
    cap: MAX_LINES, paused, kind: 'app', probe: () => whyClosed(base),
  })
  return (
    <>
      {problem && <p role="alert">{problem}</p>}
      {reconnecting && <p role="status">Connection lost. Reconnecting...</p>}
      <LogView
        lines={lines}
        dropped={dropped}
        label={`Log of ${container}`}
        empty={ended || problem ? 'No output.' : 'Waiting for output...'}
        downloadName={`${id}-${container}-${utcStamp()}.log`}
      />
      {ended && <p role="status">End of log.</p>}
    </>
  )
}

export function Logs({ app }: { app: Schemas['AppDetail'] }) {
  const keys = containerKeys(app)
  const [container, setContainer] = useState(keys[0])
  const [tail, setTail] = useState(200)
  const [since, setSince] = useState('')
  const [draft, setDraft] = useState('') // what is typed; it reaches the address only on Enter or blur
  const [grep, setGrep] = useState('')
  const [paused, setPaused] = useState(false)
  const help = useId()
  const query = streamQuery({ tail, since, grep })

  return (
    <section aria-label="Logs" className="app-logs">
      <Toolbar label="Log controls">
        <ContainerPicker keys={keys} value={container} onChange={setContainer} />
        <label className="inline-field">Tail
          <Select value={String(tail)} options={TAILS} onChange={(e) => setTail(Number(e.target.value))} />
        </label>
        <label className="inline-field">Since
          <Select value={since} options={SINCE} onChange={(e) => setSince(e.target.value)} />
        </label>
        <label className="inline-field grep-field">Server filter
          <Input type="text" value={draft} maxLength={GREP_MAX} spellCheck={false} autoComplete="off" aria-describedby={help}
            onChange={(e) => setDraft(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') setGrep(draft) }} onBlur={() => setGrep(draft)} />
        </label>
        <span className="spacer" />
        <Button size="sm" aria-pressed={paused} onClick={() => setPaused((p) => !p)}>
          {paused ? 'Resume' : 'Pause'}
        </Button>
      </Toolbar>
      <p className="field-help" id={help}>Plain text, matched after redaction. The filter restarts the stream and is never logged.</p>
      {paused && <p role="status">Paused: new lines are held and shown when you resume.</p>}
      <Stream key={`${container}|${query}`} id={app.id} container={container} query={query} paused={paused} />
    </section>
  )
}
