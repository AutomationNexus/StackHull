import { act, fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useEffect } from 'react'
import { Link, MemoryRouter, Route, Routes, useNavigate } from 'react-router'
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import type { Auth } from '../auth/context'
import { AuthContext } from '../auth/context'
import { MAIN_NAV } from '../nav'
import { SystemInfoProvider } from '../hooks/useSystemInfo'
import { attentionDoc, manyItems } from '../test/attention'
import { auth } from '../test/render'
import { res, stubFetch } from '../test/helpers'
import { AppShell } from './AppShell'
import { LeaveGuard } from './ui/LeaveGuard'

beforeEach(() => {
  localStorage.clear()
  stubFetch({}) // the shell's polls answer 404: the shell must render anyway
})

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  localStorage.clear()
  const root = document.documentElement
  delete root.dataset.theme
  delete root.dataset.pal
  root.classList.remove('calm')
})

/** A `matchMedia` whose narrow-window answer the test controls; `resize` flips it and fires `change`. */
function stubViewport(narrow: boolean) {
  const state = { narrow }
  const listeners = new Set<() => void>()
  vi.stubGlobal('matchMedia', vi.fn((media: string) => ({
    get matches() { return media.includes('max-width') && state.narrow },
    media,
    addEventListener: (_: string, cb: () => void) => listeners.add(cb),
    removeEventListener: (_: string, cb: () => void) => listeners.delete(cb),
  })))
  return {
    resize(to: boolean) {
      state.narrow = to
      act(() => listeners.forEach((cb) => cb()))
    },
  }
}

/** Navigates on a `test-go` window event: a route change with no click and no focus move, like back/forward. */
function GoOnEvent() {
  const go = useNavigate()
  useEffect(() => {
    const onGo = (e: Event) => void go((e as CustomEvent<string>).detail)
    window.addEventListener('test-go', onGo)
    return () => window.removeEventListener('test-go', onGo)
  }, [go])
  return null
}

const goTo = (to: string) => act(() => { window.dispatchEvent(new CustomEvent('test-go', { detail: to })) })

/** The shell on a few pages. */
function mount(value: Auth = auth(), route = '/') {
  return render(
    <AuthContext.Provider value={value}>
      <SystemInfoProvider>
        <MemoryRouter initialEntries={[route]}>
          <GoOnEvent />
          <Routes>
            <Route element={<AppShell />}>
              <Route index element={<><p>home page</p><Link to="/store">open the store</Link></>} />
              <Route path="apps" element={<p>installed page</p>} />
              <Route path="store" element={<p>store page</p>} />
              <Route path="settings/general" element={<label>Time zone<input id="timezone" /></label>} />
              <Route path="edited" element={<LeaveGuard when message="You have 2 unsaved changes on this page." />} />
              <Route path="*" element={<p>some page</p>} />
            </Route>
          </Routes>
        </MemoryRouter>
      </SystemInfoProvider>
    </AuthContext.Provider>,
  )
}

const drawer = () => screen.queryByRole('dialog', { name: 'Menu' })
const menuButton = () => screen.getByRole('button', { name: 'Menu' })
async function openDrawer() {
  await userEvent.click(menuButton())
  return screen.getByRole('dialog', { name: 'Menu' })
}

describe('the menu on a narrow window', () => {
  beforeEach(() => { stubViewport(true) })

  test('starts closed, and the menu button says so', async () => {
    mount()
    expect(drawer()).toBeNull()
    expect(menuButton()).toHaveAttribute('aria-expanded', 'false')
    expect(within(await openDrawer()).getAllByRole('link')).toHaveLength(MAIN_NAV.length)
    expect(menuButton()).toHaveAttribute('aria-expanded', 'true')
  })

  test('Escape closes it and the menu button has the focus again', async () => {
    mount()
    within(await openDrawer()).getByRole('link', { name: 'Store' }).focus()
    // A browser ignores focus() on anything behind an open modal (jsdom does not), so the drawer has to be gone first.
    const openAtFocus: boolean[] = []
    menuButton().addEventListener('focus', () => openAtFocus.push(drawer() !== null))
    await userEvent.keyboard('{Escape}')
    expect(drawer()).toBeNull()
    expect(menuButton()).toHaveFocus()
    expect(openAtFocus).toEqual([false])
  })

  test('its close button closes it and the menu button has the focus again', async () => {
    mount()
    await userEvent.click(within(await openDrawer()).getByRole('button', { name: 'Close menu' }))
    expect(drawer()).toBeNull()
    expect(menuButton()).toHaveFocus()
  })

  test('following a link closes it', async () => {
    mount()
    await userEvent.click(within(await openDrawer()).getByRole('link', { name: 'Apps' }))
    expect(screen.getByText('installed page')).toBeInTheDocument()
    expect(drawer()).toBeNull()
  })

  test('the link to the page already shown closes it too', async () => {
    mount()
    await userEvent.click(within(await openDrawer()).getByRole('link', { name: 'Dashboard' }))
    expect(drawer()).toBeNull()
  })

  test('a move to another page from elsewhere closes it, and coming back does not reopen it', async () => {
    mount()
    await openDrawer()
    goTo('/store')
    expect(screen.getByText('store page')).toBeInTheDocument()
    expect(drawer()).toBeNull()
    goTo('/')
    expect(screen.getByText('home page')).toBeInTheDocument()
    expect(drawer()).toBeNull()
  })

  test('a change of the query string alone keeps it open', async () => {
    mount()
    await openDrawer()
    goTo('/?tab=two')
    expect(drawer()).not.toBeNull()
  })

  test('a click beside it closes it; a click in its own padding does not', async () => {
    mount()
    const box = await openDrawer()
    vi.spyOn(box, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 0, 300, 900))
    fireEvent.click(box, { clientX: 5, clientY: 5 })
    expect(drawer()).not.toBeNull()
    fireEvent.click(box, { clientX: 350, clientY: 5 })
    expect(drawer()).toBeNull()
  })

  test('opening the search closes it', async () => {
    mount()
    await openDrawer()
    await userEvent.keyboard('{Control>}k{/Control}')
    expect(drawer()).toBeNull()
    expect(screen.getByRole('combobox')).toBeInTheDocument()
  })
})

test('a window that becomes wide closes the menu, and narrowing again does not reopen it', async () => {
  const viewport = stubViewport(true)
  mount()
  await openDrawer()
  viewport.resize(false)
  expect(drawer()).toBeNull()
  viewport.resize(true)
  expect(drawer()).toBeNull()
})

describe('the shell', () => {
  test('renders the main navigation landmark, the page and the account menu', async () => {
    mount()
    const nav = screen.getByRole('navigation', { name: 'StackHull main' })
    expect(within(nav).getAllByRole('link')).toHaveLength(MAIN_NAV.length)
    expect(within(screen.getByRole('main')).getByText('home page')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Account: admin' }))
    expect(screen.getByRole('button', { name: 'Log out' })).toBeInTheDocument()
  })

  test('log out hands back to the auth context', async () => {
    const value = auth()
    mount(value)
    await userEvent.click(screen.getByRole('button', { name: 'Account: admin' }))
    await userEvent.click(screen.getByRole('button', { name: 'Log out' }))
    expect(value.logout).toHaveBeenCalledTimes(1)
  })

  test('the theme switch sets data-theme on the root, persists and survives a remount', async () => {
    const first = mount()
    expect(document.documentElement.dataset.theme).toBe('dark')
    await userEvent.click(screen.getByRole('button', { name: 'Switch theme' }))
    expect(document.documentElement.dataset.theme).toBe('light')
    expect(localStorage.getItem('hull.theme')).toBe('light')
    first.unmount()
    mount()
    expect(document.documentElement.dataset.theme).toBe('light')
    await userEvent.click(screen.getByRole('button', { name: 'Switch theme' }))
    expect(document.documentElement.dataset.theme).toBe('dark')
  })

  test('a palette and calm motion picked in the Colours dialog apply at once and are remembered', async () => {
    mount()
    await userEvent.click(screen.getByRole('button', { name: 'Account: admin' }))
    await userEvent.click(screen.getByRole('button', { name: 'Colours' }))
    const dialog = screen.getByRole('dialog', { name: 'Colours' })
    await userEvent.click(within(dialog).getByRole('button', { name: /^Harbour/ }))
    await userEvent.click(within(dialog).getByRole('checkbox', { name: 'Calm motion' }))
    expect(document.documentElement.dataset.pal).toBe('harbour')
    expect(document.documentElement).toHaveClass('calm')
    expect(localStorage.getItem('hull.palette')).toBe('harbour')
    expect(localStorage.getItem('hull.motion')).toBe('calm')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Done' }))
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(screen.getByRole('button', { name: 'Account: admin' })).toHaveFocus()
  })

  test('a storage that throws on read still renders the defaults', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('storage blocked')
    })
    mount()
    expect(screen.getByRole('navigation', { name: 'StackHull main' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Account: admin' })).toBeInTheDocument()
    expect(document.documentElement.dataset.theme).toBe('dark')
  })

  test('a storage that throws on write still switches in memory', async () => {
    mount()
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('storage blocked')
    })
    await userEvent.click(screen.getByRole('button', { name: 'Switch theme' }))
    expect(document.documentElement.dataset.theme).toBe('light')
  })

  test('every shell control is reachable by keyboard, in a sensible order', async () => {
    mount()
    const order: string[] = []
    for (let i = 0; i < 40 && !order.includes('Account: admin'); i++) {
      await userEvent.tab()
      const el = document.activeElement as HTMLElement
      order.push(el.getAttribute('aria-label') ?? el.textContent ?? '')
    }
    // skip link, menu button (hidden by the stylesheet on a wide window), menu, then the actions
    const wanted = ['Skip to content', 'Menu', 'Dashboard', 'Settings', 'Search or jump to', 'Jobs: 0 running', 'Recent events', 'Switch theme', 'Account: admin']
    expect(order.filter((n) => wanted.includes(n))).toEqual(wanted)
    expect(order[0]).toBe('Skip to content')
  })

  test('the skip link puts the focus on the page', async () => {
    mount()
    await userEvent.tab()
    await userEvent.keyboard('{Enter}')
    expect(screen.getByRole('main')).toHaveFocus()
  })

  test('the settings menu stands beside a settings page, and only there', () => {
    const first = mount(auth(), '/settings/general')
    const menu = screen.getByRole('navigation', { name: 'Settings' })
    expect(within(menu).getByRole('link', { name: 'General' })).toHaveAttribute('aria-current', 'page')
    first.unmount()
    for (const route of ['/', '/settings', '/settings/updates', '/settings/backups']) {
      const { unmount } = mount(auth(), route)
      expect(screen.queryByRole('navigation', { name: 'Settings' }), route).toBeNull()
      unmount()
    }
  })

  test('an address with a setting in it puts the focus on that setting', () => {
    mount(auth(), '/settings/general#timezone')
    expect(screen.getByRole('textbox', { name: 'Time zone' })).toHaveFocus()
  })

  test('a new page starts at its top; another query, a setting in the address and going back leave the scroll alone', () => {
    const scrollTo = vi.fn()
    vi.stubGlobal('scrollTo', scrollTo)
    vi.stubGlobal('scrollY', 500)
    mount(auth(), '/store')
    goTo('/store?q=1')
    goTo('/settings/general#timezone')
    expect(scrollTo).not.toHaveBeenCalled()
    goTo('/store')
    expect(scrollTo).toHaveBeenCalledTimes(1)
  })

  test('log out asks first while the page has unsaved edits', async () => {
    const value = auth()
    mount(value, '/edited')
    const ask = async () => {
      await userEvent.click(screen.getByRole('button', { name: 'Account: admin' }))
      await userEvent.click(screen.getByRole('button', { name: 'Log out' }))
      return screen.getByRole('dialog', { name: 'Log out without saving?' })
    }
    expect(await ask()).toHaveTextContent('You have 2 unsaved changes on this page.')
    await userEvent.click(screen.getByRole('button', { name: 'Stay here' }))
    expect(value.logout).not.toHaveBeenCalled()
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(screen.getByRole('button', { name: 'Account: admin' })).toHaveFocus()
    await ask()
    await userEvent.click(screen.getByRole('button', { name: 'Discard and log out' }))
    expect(value.logout).toHaveBeenCalledTimes(1)
  })

  test('Fleet is in the menu on a hub only', async () => {
    const first = mount()
    expect(screen.queryByRole('link', { name: 'Fleet' })).toBeNull()
    first.unmount()
    stubFetch({ 'GET /api/settings/federation': res({ values: { role: 'hub' } }) })
    mount(auth(), '/fleet')
    const fleet = await within(screen.getByRole('navigation', { name: 'StackHull main' })).findByRole('link', { name: 'Fleet' })
    expect(fleet).toHaveAttribute('aria-current', 'page')
  })

  // the shell owns the one attention poller; the menu's count is its first reader.
  test('the shell asks for the attention list once and shows the count on the Needs attention link', async () => {
    const f = stubFetch({ 'GET /api/system/attention': res(attentionDoc([...manyItems(2, 'critical'), ...manyItems(3, 'info')])) })
    mount()
    expect(await screen.findByRole('link', { name: 'Needs attention, 2 need attention' })).toHaveAttribute('href', '/attention')
    expect(screen.getByRole('button', { name: 'Menu, 2 need attention' })).toBeInTheDocument()
    expect(f.mock.calls.filter((c) => c[0] === '/api/system/attention')).toHaveLength(1)
  })
})
