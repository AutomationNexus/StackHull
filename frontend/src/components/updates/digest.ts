import { ApiError } from '../../api/client'

export const HOLD_NOTE = 'rolled back by hand; only a manual update applies it'

/** `sha256:` plus the first 12 hex digits; a missing digest reads as a dash. */
export function shortDigest(d: string | null | undefined): string {
  return d ? d.replace(/^sha256:/, '').slice(0, 12) : '-'
}

/** Field name -> message from a 422 `detail.errors` list (the last `loc` item names the field). */
export function fieldErrors(e: unknown): Record<string, string> {
  const list = e instanceof ApiError ? (e.detail?.errors as { loc: string[]; msg: string }[] | undefined) : undefined
  return Object.fromEntries((list ?? []).map((x) => [String(x.loc[x.loc.length - 1]), x.msg]))
}
