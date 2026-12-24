/* Search over the names of the single settings. The list is a chunk of its own, fetched on the first search. */
import { useEffect, useState } from 'react'
import type { SettingEntry } from '../settings-index'

type Find = (query: string) => SettingEntry[]

export interface SettingsSearch {
  hits: SettingEntry[]
  /** The list is loaded, or could not be: the answer will not change any more. */
  ready: boolean
  failed: boolean
}

export function useSettingsSearch(query: string): SettingsSearch {
  const [find, setFind] = useState<{ run: Find | null } | null>(null)
  const wanted = query.trim() !== ''

  useEffect(() => {
    if (!wanted || find) return
    let live = true
    import('../settings-index').then(
      (m) => { if (live) setFind({ run: (q) => m.findSettings(q) }) },
      () => { if (live) setFind({ run: null }) },
    )
    return () => { live = false }
  }, [wanted, find])

  return { hits: wanted && find?.run ? find.run(query) : [], ready: find !== null, failed: find !== null && find.run === null }
}
