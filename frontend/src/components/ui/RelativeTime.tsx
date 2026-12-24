// RelativeTime: "5 min ago", with the exact time on hover and on focus. The short reading follows the clock.
import { useEffect, useId, useRef, useState } from 'react'
import { ago, when } from '../../lib/time'

const TICK_MS = 30_000

export function RelativeTime({ at, empty = 'never' }: {
  at: string | null | undefined
  /** What an absent moment reads. */
  empty?: string
}) {
  const id = useId()
  const [pos, setPos] = useState<{ left: number; top: number } | null>(null)
  const [, tick] = useState(0)
  const tip = useRef<HTMLSpanElement>(null)
  const open = pos !== null

  useEffect(() => {
    const t = setInterval(() => tick((n) => n + 1), TICK_MS)
    return () => clearInterval(t)
  }, [])
  useEffect(() => {
    if (!open) return
    // The top layer, so a scrolling table does not cut it off.
    tip.current?.showPopover?.()
    const close = () => setPos(null)
    const key = (e: KeyboardEvent) => { if (e.key === 'Escape') close() }
    document.addEventListener('keydown', key)
    window.addEventListener('scroll', close, true)
    return () => { document.removeEventListener('keydown', key); window.removeEventListener('scroll', close, true) }
  }, [open])

  if (!at) return <>{empty}</>
  const short = ago(at)
  if (!short) return <>{at}</>
  const show = (e: { currentTarget: HTMLElement }) => {
    const r = e.currentTarget.getBoundingClientRect()
    setPos({ left: Math.max(8, Math.min(r.left, window.innerWidth - 190)), top: r.bottom })
  }
  return (
    <span onMouseEnter={show} onMouseLeave={() => setPos(null)} onFocus={show} onBlur={() => setPos(null)}>
      <time className="rel-time" dateTime={at} tabIndex={0} aria-describedby={open ? id : undefined}>{short}</time>
      {pos && <span ref={tip} id={id} className="tooltip" role="tooltip" popover="manual" style={pos}>{when(at)}</span>}
    </span>
  )
}
