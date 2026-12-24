/* What this browser remembers about the installed-apps page: the starred apps and the layout. Storage is a
   convenience, never a requirement: every access is inside try/catch, and an unreadable value is an empty one. */
import { STORAGE } from '../../lib/naming'

export type Layout = 'list' | 'stack'

function read(key: string): string | null {
  try {
    return window.localStorage.getItem(key)
  } catch {
    return null
  }
}

function write(key: string, value: string): void {
  try {
    window.localStorage.setItem(key, value)
  } catch {
    // private mode, a blocked origin or a full store: the choice holds for this visit only
  }
}

export const readLayout = (): Layout => (read(STORAGE.appsLayout) === 'stack' ? 'stack' : 'list')
export const writeLayout = (layout: Layout): void => write(STORAGE.appsLayout, layout)

export function readFavourites(): string[] {
  try {
    const v: unknown = JSON.parse(read(STORAGE.appFavourites) ?? '[]')
    return Array.isArray(v) ? v.filter((x): x is string => typeof x === 'string') : []
  } catch {
    return []
  }
}

export const writeFavourites = (ids: readonly string[]): void => write(STORAGE.appFavourites, JSON.stringify(ids))
