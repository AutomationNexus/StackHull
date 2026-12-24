// FilterBar: the search field, the filters and the number of hits above a list.
import type { ReactNode } from 'react'
import { Button } from './Button'
import { Search } from './icons'

export function FilterBar({ label, search, children, count, onClear }: {
  /** Names the group: "Filter apps". */
  label: string
  search?: { label: string; value: string; onChange: (value: string) => void; placeholder?: string }
  /** Selects, Segmented controls. */
  children?: ReactNode
  /** "12 apps": announced politely when it changes. */
  count?: string
  /** Given only while a filter is set: shows "Clear filters". */
  onClear?: () => void
}) {
  return (
    <div className="filterbar" role="group" aria-label={label}>
      {search && (
        <span className="filterbar-search">
          <Search />
          <input type="search" aria-label={search.label} placeholder={search.placeholder ?? search.label} value={search.value}
            onChange={(e) => search.onChange(e.target.value)} />
        </span>
      )}
      {children}
      {onClear && <Button size="sm" variant="ghost" onClick={onClear}>Clear filters</Button>}
      {count !== undefined && <span className="filterbar-count" aria-live="polite">{count}</span>}
    </div>
  )
}
