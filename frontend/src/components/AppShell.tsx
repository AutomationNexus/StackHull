/* App shell: the `.app` grid, the collapsible sidebar, the topbar and the page column. The theme is owned here so
   the topbar's switch and the root `data-theme` never disagree.

   The sidebar has two modes. On a wide viewport it is part of the layout: expanded or the rail, and the operator's
   choice is saved. On a narrow one (1024 px or less) it always starts as the rail, whatever was saved, because an
   expanded sidebar there is an overlay drawer over the page. The drawer is opened for the page in view only: it
   closes on navigation, on Escape, on a click outside it and when focus moves out of it, and opening or closing
   it never touches the saved desktop choice. */
import { useCallback, useEffect, useState } from 'react'
import { Outlet, useLocation } from 'react-router'
import { useAuth } from '../auth/context'
import { AttentionProvider } from '../hooks/useAttention'
import { CommandPalette } from './CommandPalette'
import { Sidebar } from './shell/Sidebar'
import { Topbar } from './shell/Topbar'
import { isNarrow, readRail, watchNarrow, writeRail } from './shell/storage'
import { useTheme } from './shell/useTheme'

export function AppShell() {
  const { username, logout } = useAuth()
  const theme = useTheme()
  const { pathname: page } = useLocation()
  const [saved, setSaved] = useState(readRail) // the desktop choice: true rail, false expanded, null never chosen
  const [narrow, setNarrow] = useState(isNarrow)
  const [drawerOpen, setDrawerOpen] = useState(false)
  const [palette, setPalette] = useState(false)

  // Any move to another page closes the drawer: a sidebar link, the command palette, a link in the page,
  // back/forward. It stays closed when the operator comes back to the page it was opened on. A page that only
  // rewrites its query string keeps it open. The sidebar's own links also close it, which covers a click on the
  // page already shown.
  const [shownPage, setShownPage] = useState(page)
  if (shownPage !== page) {
    setShownPage(page)
    setDrawerOpen(false)
  }

  useEffect(() => watchNarrow(() => {
    setNarrow(isNarrow())
    setDrawerOpen(false) // crossing the breakpoint always lands on the mode's own start state
  }), [])

  const drawer = narrow && drawerOpen
  const rail = narrow ? !drawer : saved === true

  function toggleRail() {
    if (narrow) {
      setDrawerOpen(!drawer) // the drawer only: the saved desktop choice stays as it was
      return
    }
    writeRail(!rail) // the operator's choice wins over the default from now on
    setSaved(!rail)
  }

  const closeDrawer = useCallback(() => setDrawerOpen(false), [])

  // The attention provider lives here, inside the authed shell, so `/login` and `/setup` never poll it and the
  // sidebar badge, the dashboard panel and the `/attention` page all read one answer.
  return (
    <AttentionProvider>
      <div className="app" data-nav={rail ? 'rail' : 'full'}>
        <Sidebar rail={rail} onToggleRail={toggleRail} onCloseDrawer={drawer ? closeDrawer : undefined} />
        <div className="app-main">
          <Topbar username={username} onLogout={() => void logout()} theme={theme}
            onOpenPalette={() => setPalette(true)} />
          {/* `.content` until the page bodies convert: the unconverted pages rely on its list and form rules, and
              its padding and max width match `.page`. */}
          <main className="content">
            <Outlet />
          </main>
        </div>
        <CommandPalette open={palette} onOpen={() => setPalette(true)} onClose={() => setPalette(false)} />
      </div>
    </AttentionProvider>
  )
}
