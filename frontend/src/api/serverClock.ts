/* The server's clock, as far as the browser can tell. Pushes are stamped by the hub, so "how long ago" has to be
   measured on the hub's clock, not the browser's: a browser clock minutes behind would keep a quiet agent green.
   Every answer carries the server's `Date`; the offset from the local clock is remembered and `serverNow()` applies
   it. Without a usable header (a stub, a proxy that drops it) the offset stays as it was, zero at first. */

let offsetMs = 0

/** Remember the offset from one answer's `Date` header; anything that is not a date changes nothing. */
export function noteServerDate(read: () => string | null | undefined): void {
  try {
    const header = read()
    const parsed = header ? Date.parse(header) : Number.NaN
    // `Date` has whole-second resolution, so the server's true time is up to a second later than the header says.
    if (Number.isFinite(parsed)) offsetMs = parsed - Date.now()
  } catch {
    // a response without readable headers: keep the last offset
  }
}

/** Now on the server's clock, in epoch milliseconds. */
export function serverNow(): number {
  return Date.now() + offsetMs
}

/** Forget the offset (tests). */
export function resetServerClock(): void {
  offsetMs = 0
}
