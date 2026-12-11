import { FitAddon } from '@xterm/addon-fit'
import { Terminal } from '@xterm/xterm'
import '@xterm/xterm/css/xterm.css'
import { useCallback, useEffect, useRef, useState } from 'react'
import { post, type Schemas } from '../../../api/client'
import { Button } from '../../../components/ui/Button'
import { Toolbar } from '../../../components/ui/Toolbar'
import { ContainerPicker } from '../ContainerPicker'
import { containerKeys } from '../containers'
import { closedMessage } from '../shellClose'

type Ticket = Schemas['TicketOut']

const IDLE_MS = 15 * 60_000
const MAX_MS = 60 * 60_000
const RESIZE_DEBOUNCE_MS = 150

const clock = (ms: number) => {
  const s = Math.max(0, Math.ceil(ms / 1000))
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
}

/** `ws:`/`wss:` on the page's own origin; the ticket goes in the first frame, never here. */
const socketUrl = (id: string, container: string) =>
  `${window.location.protocol === 'https:' ? 'wss:' : 'ws:'}//${window.location.host}/api/apps/${id}/exec?container=${encodeURIComponent(container)}`

/** The xterm theme from the design tokens (the log well), read when a session opens so it follows the theme. */
function tokenTheme(): Record<string, string> {
  const css = getComputedStyle(document.documentElement)
  const pick = { background: '--bg-log', foreground: '--fg-log', cursor: '--accent-text', selectionBackground: '--accent-tint' }
  return Object.fromEntries(Object.entries(pick).map(([k, v]) => [k, css.getPropertyValue(v).trim()]).filter(([, v]) => v !== ''))
}
const tokenFont = () => getComputedStyle(document.documentElement).getPropertyValue('--font-mono').trim() || undefined

type Phase = 'idle' | 'asking' | 'warn' | 'open' | 'closed'

/** One shell; the parent re-keys it per container, so a switch tears the old terminal and socket down. */
function Session({ id, container }: { id: string; container: string }) {
  const host = useRef<HTMLDivElement>(null)
  const stop = useRef<() => void>(() => {})
  const alive = useRef(true)
  const [phase, setPhase] = useState<Phase>('idle')
  const [note, setNote] = useState<string | null>(null)
  const [pending, setPending] = useState<{ ticket: Ticket; until: number } | null>(null)
  const [clocks, setClocks] = useState<{ idle: number; max: number } | null>(null)

  useEffect(() => {
    alive.current = true
    return () => { alive.current = false; stop.current() }
  }, [])

  const open = useCallback((t: Ticket) => {
    stop.current()
    const term = new Terminal({ cursorBlink: true, theme: tokenTheme(), fontFamily: tokenFont() })
    const fit = new FitAddon()
    term.loadAddon(fit)
    // Keyboard focus must never be trapped in the terminal (WCAG 2.1.2): Tab and Shift+Tab leave it. A tab
    // character for the shell itself is still one chord away, Ctrl+I, which every terminal sends as `\t`.
    term.attachCustomKeyEventHandler((e) =>
      e.key === 'Tab' && !e.ctrlKey && !e.altKey && !e.metaKey ? false : true)
    term.open(host.current as HTMLDivElement)
    fit.fit()
    const ws = new WebSocket(socketUrl(id, container))
    ws.binaryType = 'arraybuffer'
    const started = Date.now()
    let typed = started
    let timer: ReturnType<typeof setTimeout> | undefined
    const sendSize = () => {
      if (ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: 'resize', rows: term.rows, cols: term.cols }))
    }
    const watcher = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(() => {
      clearTimeout(timer)
      timer = setTimeout(() => { fit.fit(); sendSize() }, RESIZE_DEBOUNCE_MS)
    })
    watcher?.observe(host.current as HTMLDivElement)
    const tick = setInterval(() => {
      const now = Date.now()
      setClocks({ idle: typed + IDLE_MS - now, max: started + MAX_MS - now })
    }, 1000)
    let done = false
    const teardown = () => {
      if (done) return
      done = true
      clearInterval(tick)
      clearTimeout(timer)
      watcher?.disconnect()
      ws.onclose = null
      ws.close()
      term.dispose()
    }
    stop.current = teardown
    term.onData((d) => {
      typed = Date.now()
      if (ws.readyState === WebSocket.OPEN) ws.send(new TextEncoder().encode(d))
    })
    ws.onopen = () => {
      ws.send(JSON.stringify({ ticket: t.ticket }))
      sendSize()
      setClocks({ idle: IDLE_MS, max: MAX_MS })
      setPhase('open')
    }
    ws.onmessage = (e: MessageEvent<unknown>) => {
      if (typeof e.data !== 'string') term.write(new Uint8Array(e.data as ArrayBuffer)) // text frames carry nothing
    }
    ws.onclose = (e) => {
      clearInterval(tick)
      setNote(closedMessage(e.code, e.reason))
      setPhase('closed')
    }
    setPhase('asking')
  }, [id, container])

  const connect = useCallback(async (confirmed = false) => {
    setNote(null)
    setPending(null)
    setPhase('asking')
    try {
      // A 403 reauth_required opens the ReauthDialog inside `post` and retries once after it succeeds.
      const t = await post<Ticket>(`/api/apps/${id}/exec/ticket`, { container })
      if (!alive.current) return // the tab or container changed while the ticket (or a re-auth) was pending
      if (t.risky && !confirmed) {
        setPending({ ticket: t, until: Date.now() + t.expires_in * 1000 })
        setPhase('warn')
      } else {
        open(t)
      }
    } catch (e) {
      setNote(e instanceof Error ? e.message : 'Request failed')
      setPhase('idle')
    }
  }, [id, container, open])

  const openAnyway = () => {
    // The ticket is single-use and short-lived: one that sat past its time is replaced, not sent.
    if (pending && Date.now() < pending.until) open(pending.ticket)
    else void connect(true)
  }

  const live = phase === 'open'
  return (
    <>
      {note && <p role={phase === 'closed' ? 'status' : 'alert'}>{note}</p>}
      {phase === 'warn' && pending && (
        <div role="alert" className="confirm-box">
          <p>{`This container is risky: ${pending.ticket.risks.join(', ')}. A shell here can reach the host or the Docker daemon.`}</p>
          <div className="actions row">
            <Button variant="danger" onClick={openAnyway}>Open anyway</Button>
            <Button onClick={() => { setPending(null); setPhase('idle') }}>Cancel</Button>
          </div>
        </div>
      )}
      {(phase === 'idle' || phase === 'closed') && (
        <Button variant="primary" onClick={() => void connect()}>{phase === 'closed' ? 'Reconnect' : 'Connect'}</Button>
      )}
      {live && clocks && (
        <p role="timer" className="muted shell-clock">{`Idle timeout in ${clock(clocks.idle)} (typing resets it). Session limit in ${clock(clocks.max)}.`}</p>
      )}
      {(phase === 'open' || phase === 'closed') && (
        <p className="muted shell-keys">Tab and Shift+Tab leave the terminal. Press Ctrl+I to send a Tab.</p>
      )}
      <div ref={host} className="term-frame" aria-label={`Shell of ${container}`} hidden={phase !== 'open' && phase !== 'closed' && phase !== 'asking'} />
    </>
  )
}

export function Shell({ app }: { app: Schemas['AppDetail'] }) {
  const keys = containerKeys(app)
  const [container, setContainer] = useState(keys[0])
  return (
    <section aria-label="Shell" className="app-shell-tab">
      <p className="muted">An interactive shell inside the container. Sessions end after 15 minutes idle or 60 minutes in total.</p>
      {keys.length > 1 && (
        <Toolbar label="Shell controls">
          <ContainerPicker keys={keys} value={container} onChange={setContainer} />
        </Toolbar>
      )}
      <Session key={container} id={app.id} container={container} />
    </section>
  )
}
