/* Guarded parsing of server-sent events (WP-318, UI-12). An EventSource handler that throws on one partial or
   malformed event stops that view for good and says nothing, so a bad event is skipped and counted instead,
   and a run of bad ones is reported. */

/** The text shown when a stream keeps sending data that cannot be read. */
export const UNREADABLE = 'The stream sent data that could not be read.'

/** Waits before each reopen of a dropped stream: 1 s, 2 s, then 4 s. A job stream and an app or daemon log
    stream share it, so the three reconnects are the whole budget and never an endless loop. */
export const RECONNECT_MS = [1000, 2000, 4000]

/** This many bad events in a row end the stream and report it. */
export const BAD_EVENT_LIMIT = 3

/** The fields a log view hands to the renderer; when present they must be strings (WP-329). */
const TEXT_FIELDS = ['line', 'message'] as const

/**
 * The event in `data`, or `null` when it is not JSON, not an object, has no string `type`, or carries a `line`
 * or `message` that is present but not a string (WP-329: a log pane must never receive a non-string to render).
 * An absent `line`/`message` is fine; `null` is present and is refused.
 */
export function parseEvent<T extends { type: string }>(data: string): T | null {
  try {
    const v: unknown = JSON.parse(data)
    if (typeof v !== 'object' || v === null || Array.isArray(v) || typeof (v as { type?: unknown }).type !== 'string') {
      return null
    }
    const rec = v as Record<string, unknown>
    for (const field of TEXT_FIELDS) {
      if (field in rec && typeof rec[field] !== 'string') return null
    }
    return v as T
  } catch {
    /* a partial or malformed event is skipped */
  }
  return null
}

/**
 * A parser for one stream: bad events yield `null`, a good one resets the count, and the `limit`-th bad event
 * in a row calls `onGiveUp` once (the caller closes the stream and shows `UNREADABLE`).
 */
export function guardedParser<T extends { type: string }>(onGiveUp: () => void, limit = BAD_EVENT_LIMIT): (data: string) => T | null {
  let bad = 0
  return (data) => {
    const ev = parseEvent<T>(data)
    if (ev) {
      bad = 0
      return ev
    }
    bad += 1
    if (bad === limit) onGiveUp()
    return null
  }
}
