import type { Schemas } from '../../../api/client'
import { LogView } from '../../../components/ui/LogView'
import { Button } from '../../../components/ui/Button'
import { Select } from '../../../components/ui/Field'
import { Toolbar } from '../../../components/ui/Toolbar'
import { useLogStream } from '../../../hooks/useLogStream'
import { utcStamp } from '../../../lib/download'
import { MAX_LINES, TAILS, streamQuery, whyClosed } from '../../../lib/logs'
import { ContainerPicker } from '../ContainerPicker'
import { containerKeys } from '../containers'
import { useState } from 'react'

export { MAX_LINES } // the tab's tests (and anything else that sizes a log pane) read the cap from here

/** One stream; the parent re-keys it per container and tail, so a switch starts from an empty log. */
function Stream({ id, container, tail, paused }: { id: string; container: string; tail: number; paused: boolean }) {
  const base = `/api/apps/${id}/logs?container=${encodeURIComponent(container)}`
  const { lines, dropped, ended, problem, reconnecting } = useLogStream(`${base}${streamQuery({ tail })}`, {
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
  const [paused, setPaused] = useState(false)

  return (
    <section aria-label="Logs" className="app-logs">
      <Toolbar label="Log controls">
        <ContainerPicker keys={keys} value={container} onChange={setContainer} />
        <label className="inline-field">Tail
          <Select value={String(tail)} options={TAILS} onChange={(e) => setTail(Number(e.target.value))} />
        </label>
        <span className="spacer" />
        <Button size="sm" aria-pressed={paused} onClick={() => setPaused((p) => !p)}>
          {paused ? 'Resume' : 'Pause'}
        </Button>
      </Toolbar>
      {paused && <p role="status">Paused: new lines are held and shown when you resume.</p>}
      <Stream key={`${container}|${tail}`} id={app.id} container={container} tail={tail} paused={paused} />
    </section>
  )
}
