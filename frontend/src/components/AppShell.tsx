/* App shell: the floating top bar, the way to the page (area tabs or breadcrumb), the settings menu beside a settings
   page, and the page. The look (theme, palette, calm motion) is owned here, so the top bar and the root element never
   disagree.

   On a narrow window the main menu is a drawer, opened for the page in view only: it closes on any move to another
   page, and when the window becomes wide. */
import { useCallback, useEffect, useRef, useState } from 'react'
import { Outlet, useLocation, useNavigationType } from 'react-router'
import { AttentionProvider } from '../hooks/useAttention'
import { useFleetHub } from '../hooks/useFleetHub'
import { isSettingsPage } from '../nav'
import { CommandPalette } from './CommandPalette'
import { Drawer } from './shell/Drawer'
import { PageNav } from './shell/PageNav'
import { SettingsMenu } from './shell/SettingsMenu'
import { MENU_BUTTON, Topbar } from './shell/Topbar'
import { watchNarrow } from './shell/storage'
import { useRevealHash } from './shell/useRevealHash'
import { useTheme } from './shell/useTheme'
import { closeModalTo } from './useModal'

export function AppShell() {
  const look = useTheme()
  const fleet = useFleetHub()
  const { pathname: page, hash } = useLocation()
  const move = useNavigationType()
  const [drawer, setDrawer] = useState(false)
  const [palette, setPalette] = useState(false)
  useRevealHash()

  // Any move to another page closes the drawer: one of its links, the command palette, back/forward. It stays closed
  // when the operator comes back. A page that only rewrites its query string keeps it open.
  const [shownPage, setShownPage] = useState(page)
  if (shownPage !== page) {
    setShownPage(page)
    setDrawer(false)
  }

  useEffect(() => watchNarrow(() => setDrawer(false)), [])

  // A new page starts at its top. Not one whose address points at a setting (useRevealHash goes there), not the same
  // page with another query, and back and forward are left to the browser, which knows where the page was.
  const scrolledFor = useRef(page)
  useEffect(() => {
    if (scrolledFor.current === page) return
    scrolledFor.current = page
    if (move !== 'POP' && !hash && window.scrollY > 0) window.scrollTo(0, 0)
  }, [page, move, hash])

  const openPalette = useCallback(() => { setDrawer(false); setPalette(true) }, [])
  const closePalette = useCallback(() => setPalette(false), [])
  const settings = isSettingsPage(page)

  // The attention provider lives here, inside the authed shell, so `/login` and `/setup` never poll it and the
  // menu's count, the dashboard panel and the `/attention` page all read one answer.
  return (
    <AttentionProvider>
      <div className="app">
        {/* A button, not a link: the address keeps its own hash. */}
        <button type="button" className="skip" onClick={() => document.getElementById('content')?.focus()}>Skip to content</button>
        <Topbar look={look} fleet={fleet} menuOpen={drawer} onOpenMenu={() => setDrawer(true)} onOpenPalette={openPalette} />
        <div className={settings ? 'app-main has-menu' : 'app-main'}>
          {settings && <SettingsMenu />}
          <div className="app-page">
            <PageNav />
            <main className="content" id="content" tabIndex={-1}>
              <Outlet />
            </main>
          </div>
        </div>
        {drawer && (
          <Drawer fleet={fleet} onNavigate={() => setDrawer(false)}
            onClose={() => closeModalTo(MENU_BUTTON, () => setDrawer(false))} />
        )}
        <CommandPalette open={palette} onOpen={openPalette} onClose={closePalette} />
      </div>
    </AttentionProvider>
  )
}
