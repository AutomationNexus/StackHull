/* What the settings search and the command palette can find below page level. One file per page in ./pages, so a page
   and its entries change together and two pages never edit the same file. Load this lazily (`import()`): it is only
   needed once somebody searches. */

export interface SettingEntry {
  /** The name on the page, word for word. */
  label: string
  /** The page, and the id of the row or section when it has one: `/settings/general#timezone`. */
  to: string
  /** Other words people may type, separated by spaces. */
  words?: string
}

const files = import.meta.glob<SettingEntry[]>(['./pages/*.ts', '!./pages/*.test.ts'], { eager: true, import: 'default' })

export const SETTINGS_INDEX: readonly SettingEntry[] = Object.keys(files).sort().flatMap((k) => files[k])

/** Every word typed must occur in the name, the extra words or the path. */
export function findSettings(query: string, index: readonly SettingEntry[] = SETTINGS_INDEX): SettingEntry[] {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean)
  if (words.length === 0) return []
  const starts = (e: SettingEntry) => (e.label.toLowerCase().startsWith(words[0]) ? 0 : 1)
  return index
    .filter((e) => { const text = `${e.label} ${e.words ?? ''} ${e.to}`.toLowerCase(); return words.every((w) => text.includes(w)) })
    .sort((a, b) => starts(a) - starts(b))
}
