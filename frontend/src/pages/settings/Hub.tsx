/* Settings hub: every settings page as a tile, in the groups of the settings menu, and a search over the names of the
   single settings. The names come from settings-index (loaded on the first search); the command palette uses them too. */
import { useState } from 'react'
import { Link } from 'react-router'
import { Input } from '../../components/ui/Field'
import { PageHeader } from '../../components/ui/PageHeader'
import { useSettingsSearch } from '../../hooks/useSettingsSearch'
import { pageOf, SETTINGS_GROUPS, type SettingsPage } from '../../nav'

const TILES = SETTINGS_GROUPS.map((g) => ({ label: g.label, pages: [...g.pages, ...(g.also ?? [])] }))

function Tiles({ pages }: { pages: readonly SettingsPage[] }) {
  return (
    <ul className="tiles hub-tiles">
      {pages.map(({ path, label, summary, icon: Icon }) => (
        <li key={path}>
          <Link to={path}>
            <span className="hub-icon"><Icon size={20} /></span>
            <span><b>{label}</b>{' '}<small>{summary}</small></span>
          </Link>
        </li>
      ))}
    </ul>
  )
}

export function Hub() {
  const [query, setQuery] = useState('')
  const words = query.toLowerCase().split(/\s+/).filter(Boolean)
  const { hits, ready, failed } = useSettingsSearch(query)
  const pages = words.length === 0 ? []
    : TILES.flatMap((g) => g.pages).filter((p) => words.every((w) => `${p.label} ${p.summary}`.toLowerCase().includes(w)))
  const total = pages.length + hits.length

  return (
    <>
      <PageHeader title="Settings" summary="Everything you set once. Daily work is in the menu at the top."
        actions={<Input type="search" aria-label="Search settings" className="hub-search" value={query}
          placeholder="For example token or time zone" onChange={(e) => setQuery(e.target.value)} />} />
      <p className="sr-only" aria-live="polite">{words.length > 0 && ready ? `${total} ${total === 1 ? 'result' : 'results'}` : ''}</p>
      {words.length === 0 ? TILES.map((g) => (
        <section key={g.label} className="hub-group">
          <h2>{g.label}</h2>
          <Tiles pages={g.pages} />
        </section>
      )) : (
        <section className="hub-group" aria-label="Search results">
          {pages.length > 0 && <Tiles pages={pages} />}
          {hits.length > 0 && (
            <ul className="tiles hub-hits">
              {hits.map((h) => (
                <li key={`${h.to} ${h.label}`}>
                  <Link to={h.to}><b>{h.label}</b>{' '}<small>{pageOf(h.to.split(/[?#]/)[0])?.label}</small></Link>
                </li>
              ))}
            </ul>
          )}
          {failed && <p className="muted">The single settings can't be searched right now. Reload the page to try again.</p>}
          {ready && !failed && total === 0 && <p className="muted">No setting found.</p>}
        </section>
      )}
    </>
  )
}
