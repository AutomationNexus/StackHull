import { act, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { AttentionProvider } from '../../hooks/useAttention'
import { MAIN_NAV, NAV_ICONS } from '../../nav'
import { attentionDoc, manyItems } from '../../test/attention'
import { res, stubFetch } from '../../test/helpers'
import { MainMenu } from './MainMenu'

const URL = 'GET /api/system/attention'

beforeEach(() => {
  stubFetch({}) // a quiet host, unless a test answers otherwise
})
afterEach(() => vi.unstubAllGlobals())

function mount(route = '/', fleet = false) {
  return render(
    <MemoryRouter initialEntries={[route]}>
      <AttentionProvider>
        <MainMenu fleet={fleet} />
      </AttentionProvider>
    </MemoryRouter>,
  )
}

/** Let the attention request and its state updates settle. */
const settle = () => act(async () => { for (let i = 0; i < 8; i++) await Promise.resolve() })
const links = () => within(screen.getByRole('navigation', { name: 'StackHull main' })).getAllByRole('link')
const attentionLink = () => screen.getByRole('link', { name: /^Needs attention/ })
const marked = () => links().filter((l) => l.hasAttribute('aria-current')).map((l) => [l.getAttribute('aria-label'), l.getAttribute('aria-current')])

test('every main entry is a link named by its label, in order, with a decorative glyph', () => {
  mount()
  expect(links().map((l) => l.getAttribute('aria-label'))).toEqual(MAIN_NAV.map((n) => n.label))
  expect(links().map((l) => l.getAttribute('href'))).toEqual(MAIN_NAV.map((n) => n.path))
  for (const l of links()) expect(l.querySelector('svg')).toHaveAttribute('aria-hidden', 'true') // the label names the link
})

test('Fleet comes before Settings, and only when asked for', () => {
  const first = mount()
  expect(screen.queryByRole('link', { name: 'Fleet' })).toBeNull()
  first.unmount()
  mount('/', true)
  expect(links().map((l) => l.getAttribute('aria-label')).slice(-2)).toEqual(['Fleet', 'Settings'])
})

test('the Needs attention entry is the second link, with its own glyph and no count on a quiet host', async () => {
  mount()
  await settle()
  expect(links()[1]).toHaveAttribute('href', '/attention')
  expect(links()[1]).toHaveAttribute('aria-label', 'Needs attention')
  expect(NAV_ICONS['/attention']).not.toBe(NAV_ICONS['/settings/notifications']) // a bell ring, not the settings bell
  expect(document.querySelector('.nav-badge')).toBeNull()
})

test('no count while the first answer is on its way', () => {
  vi.stubGlobal('fetch', vi.fn(() => new Promise(() => undefined)))
  mount()
  expect(document.querySelector('.nav-badge')).toBeNull()
  expect(attentionLink()).toHaveAttribute('aria-label', 'Needs attention')
})

test('the count is critical and warning items, never info, and the link name carries the number', async () => {
  stubFetch({ [URL]: res(attentionDoc([
    ...manyItems(2, 'critical'), ...manyItems(1, 'warning'), ...manyItems(4, 'info'),
  ])) })
  mount()
  await settle()
  expect(document.querySelectorAll('.nav-badge')).toHaveLength(1) // this entry only
  const link = screen.getByRole('link', { name: 'Needs attention, 3 need attention' })
  expect(link).toHaveAttribute('href', '/attention')
  expect(link.querySelector('.nav-badge')).toHaveTextContent('3')
  expect(screen.getByRole('link', { name: 'Dashboard' })).toHaveAttribute('aria-label', 'Dashboard')
})

test('info items alone raise no count', async () => {
  stubFetch({ [URL]: res(attentionDoc(manyItems(5, 'info'))) })
  mount()
  await settle()
  expect(document.querySelector('.nav-badge')).toBeNull()
  expect(attentionLink()).toHaveAttribute('aria-label', 'Needs attention')
})

test('the count and the name are both capped at 99+', async () => {
  stubFetch({ [URL]: res(attentionDoc(manyItems(120))) })
  mount()
  await settle()
  expect(document.querySelector('.nav-badge')).toHaveTextContent('99+')
  expect(attentionLink()).toHaveAttribute('aria-label', 'Needs attention, 99+ need attention')
})

// WCAG 2.5.3 (axe `label-content-name-mismatch`): axe joins the link's text nodes with no separator, so the label and
// the count need a space between them, and the name must hold the visible words as one run ("attention 2", not "attention2").
const words = (s: string) => s.toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim()

test.each([3, 120])('the visible text of the link, with %i items, is contained in its accessible name', async (n) => {
  stubFetch({ [URL]: res(attentionDoc(manyItems(n))) })
  mount()
  await settle()
  const link = attentionLink()
  expect(link.textContent).toBe(`Needs attention ${n > 99 ? '99+' : n}`)
  expect(words(link.getAttribute('aria-label') ?? '')).toContain(words(link.textContent ?? ''))
})

test('99 is shown as it is', async () => {
  stubFetch({ [URL]: res(attentionDoc(manyItems(99))) })
  mount()
  await settle()
  expect(document.querySelector('.nav-badge')).toHaveTextContent(/^99$/)
})

test('a first-load failure draws no count', async () => {
  stubFetch({ [URL]: res({ code: 'internal', message: 'down' }, 500) })
  mount()
  await settle()
  expect(document.querySelector('.nav-badge')).toBeNull()
  expect(attentionLink()).toHaveAttribute('aria-label', 'Needs attention')
})

// An entry stays marked on every page of its area; only its own first page is "page".
test.each([
  ['/', 'Dashboard', 'page'],
  ['/apps', 'Apps', 'page'],
  ['/apps/', 'Apps', 'page'],
  ['/apps/sonarr', 'Apps', 'true'],
  ['/links', 'Apps', 'true'],
  ['/jobs/abc', 'Activity', 'true'],
  ['/settings/updates', 'Updates', 'page'],
  ['/settings/dns', 'Settings', 'true'],
  ['/fleet', 'Settings', 'true'],
])('%s marks %s and nothing else', (route, label, value) => {
  mount(route)
  expect(marked()).toEqual([[label, value]])
})

test('on a hub the fleet page marks Fleet, not Settings', () => {
  mount('/fleet', true)
  expect(marked()).toEqual([['Fleet', 'page']])
})

test('an address the panel does not know marks nothing', () => {
  mount('/nowhere')
  expect(marked()).toEqual([])
})
