import type { Page } from '@playwright/test'
import { expect, test } from './fixtures'
import { WIDTHS, axe, cases, expectNoFailures, invariants, setTheme, settle } from './visual-helpers'

// The dashboard's states. The ROUTES table in visual.spec.ts opens it once, with the seeded host (a full disk, a late
// schedule); here every other state is pinned. Same checks per case as every other visual case (visual-helpers.ts).

test.use({ viewport: { width: 1440, height: 900 }, reducedMotion: 'reduce' })
// a case that holds an answer back leaves its request open; without this the page closes on a pending route
test.afterEach(({ page }) => page.unrouteAll({ behavior: 'ignoreErrors' }))

interface App { id: string; name: string; state: string; unhealthy?: boolean; update_available?: boolean }

const note = (n: number) => ({
  id: `net.segment:${n}`, kind: 'net.segment', severity: 'info', title: `Note ${n}`, detail: 'For your information.',
  app_id: null, since: null, action: null,
})
const quiet = (notes = 0) => ({
  generated_at: new Date().toISOString(), counts: { critical: 0, warning: 0, info: notes },
  items: Array.from({ length: notes }, (_, i) => note(i + 1)),
})
const urgentItem = (n: number, over: Record<string, unknown> = {}) => ({
  id: `job.failed:${n}`, kind: 'job.failed', severity: 'warning', title: `Backup of app ${n} failed`,
  detail: 'The last run stopped with an error. The set before it is still there.', app_id: 'sonarr',
  since: new Date(Date.now() - n * 3_600_000).toISOString(), action: { label: 'Open the job', to: '/jobs' }, ...over,
})
const urgent = (n: number) => ({
  generated_at: new Date().toISOString(), counts: { critical: 1, warning: n - 1, info: 0 },
  items: Array.from({ length: n }, (_, i) => urgentItem(i + 1, i === 0 ? { severity: 'critical', title: 'The data disk is almost full' } : {})),
})

const pinAttention = (page: Page, doc: unknown) =>
  page.route('**/api/system/attention', (route) => route.fulfill({ json: doc }))
const isInstalled = (url: URL) => url.pathname === '/api/apps' && url.searchParams.get('installed') === 'true'
/** The fake backend's own installed list, changed by `change`, so every row keeps the fields the API really sends. */
const pinApps = (page: Page, change: (apps: App[]) => App[]) => page.route(isInstalled, async (route) => {
  const response = await route.fetch()
  const list = await response.json() as { apps: App[] }
  await route.fulfill({ response, json: { ...list, apps: change(list.apps) } })
})
const running = (apps: App[]) => apps.map((a) => ({ ...a, state: 'running', unhealthy: false }))
/** `n` apps from the seeded ones, each with its own id and name. */
const many = (n: number) => (apps: App[]) => Array.from({ length: n }, (_, i) => {
  const from = apps[i % apps.length]
  const turn = Math.floor(i / apps.length)
  return {
    ...from, id: turn ? `${from.id}-${turn + 1}` : from.id, name: turn ? `${from.name} ${turn + 1}` : from.name,
    state: i === 3 || i === n - 1 ? 'stopped' : 'running', unhealthy: i === 5, update_available: i % 6 === 0,
  }
})
const GIB = 1024 ** 3
/** The host's own figures: the PC or runner that serves the fake backend has other ones, or none, and no Docker
    network whose address it could listen on. */
const pinHost = async (page: Page) => {
  await page.route('**/api/system/info', async (route) => {
    const response = await route.fetch()
    const body = await response.json() as { network: object; listeners: object }
    await route.fulfill({ response, json: { ...body, network: { ...body.network, exists: true }, listeners: { ...body.listeners, bridge_up: true } } })
  })
  await page.route('**/api/system/stats', async (route) => {
    const response = await route.fetch()
    const disk = (name: string, path: string, percent: number, total: number) =>
      ({ name, path, percent, total: total * GIB, used: total * GIB * percent / 100, free: total * GIB * (1 - percent / 100) })
    await route.fulfill({ response, json: { ...await response.json(), host: {
      available: true, cpu_percent: 18, cpu_count: 8, uptime_seconds: 41 * 86_400, load: null,
      memory: { percent: 35, total: 32 * GIB, used: 11.2 * GIB, available: 20.8 * GIB },
      disks: [disk('System', '/', 34, 250), disk('Data', '/srv/data', 83, 16_000)],
    } } })
  })
}
/** Every port forward ticked off: a finished install. */
const pinForwards = (page: Page) => page.route('**/api/system/forwards', async (route) => {
  const response = await route.fetch()
  const { forwards } = await response.json() as { forwards: object[] }
  await route.fulfill({ response, json: { forwards: forwards.map((f) => ({ ...f, state: 'done', open: false })) } })
})
const hero = (page: Page) => page.getByRole('region', { name: 'Server status' })

test('@fake-only visual: dashboard, everything is running', async ({ page }, info) => {
  test.setTimeout(120_000) // six axe scans per case at all three widths
  await pinAttention(page, quiet())
  await pinApps(page, (apps) => running(many(12)(apps)))
  await pinHost(page)
  await pinForwards(page)
  await page.goto('/')
  await settle(page)
  await expect(page.getByRole('heading', { name: 'Everything is running' })).toBeVisible()
  await expect(page.getByRole('list', { name: 'Host figures' }).getByRole('listitem')).toHaveCount(4)
  await expect(page.getByRole('list', { name: 'Needs you' })).toHaveCount(0)
  const screens = await page.evaluate(() => document.documentElement.scrollHeight / 900)
  info.annotations.push({ type: 'height', description: `${screens.toFixed(2)} screens` })
  const failures = await cases(page, info, 'dashboard-good')
  if (screens > 2) failures.push(`the page is ${screens.toFixed(2)} screens tall at 1440x900, the target is at most two`)
  expectNoFailures(failures)
})

test('@fake-only visual: dashboard, six things need the operator and one app is stopped', async ({ page }, info) => {
  test.setTimeout(120_000)
  await pinAttention(page, urgent(6))
  await pinApps(page, (apps) => running(apps).map((a, i) => (i === 0 ? { ...a, state: 'stopped' } : a)))
  await page.goto('/')
  await settle(page)
  await expect(page.getByRole('heading', { name: '6 things need you' })).toBeVisible()
  await expect(page.getByRole('list', { name: 'Needs you' }).getByRole('listitem')).toHaveCount(4)
  await expect(hero(page).getByRole('link', { name: 'Show all (6)' })).toHaveAttribute('href', '/attention')
  expectNoFailures(await cases(page, info, 'dashboard-needs-you'))
})

test('@fake-only visual: dashboard, no app is installed yet', async ({ page }, info) => {
  test.setTimeout(120_000)
  await pinAttention(page, quiet())
  await pinApps(page, () => [])
  await page.goto('/')
  await settle(page)
  await expect(page.getByRole('heading', { name: 'Ready for your first app' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Open the store' })).toBeVisible()
  expectNoFailures(await cases(page, info, 'dashboard-no-apps'))
})

test('@fake-only visual: dashboard, 28 apps', async ({ page }, info) => {
  test.setTimeout(240_000) // the short list and the whole one
  await pinAttention(page, quiet())
  await pinApps(page, many(28))
  await pinHost(page)
  await page.goto('/')
  await settle(page)
  const tiles = page.getByRole('list', { name: 'Installed apps' }).locator(':scope > li')
  await expect(tiles).toHaveCount(18)
  await expect(tiles.filter({ hasText: 'Stopped' })).toHaveCount(2) // the last app is stopped: it is not left out
  const failures = await cases(page, info, 'dashboard-many')
  await page.getByRole('button', { name: 'Show all 28 apps' }).click()
  await expect(tiles).toHaveCount(28)
  failures.push(...await cases(page, info, 'dashboard-many-all'))
  expectNoFailures(failures)
})

// every answer of the page is held back, so the first paint is the only one: no figure and no verdict before an answer
test('@fake-only visual: dashboard while it loads', async ({ page }, info) => {
  test.setTimeout(120_000)
  const never = () => new Promise<void>(() => {})
  for (const path of ['apps?installed=true', 'updates', 'certs', 'backups', 'activity?*', 'system/schedules', 'system/stats', 'system/attention', 'system/forwards']) {
    await page.route(`**/api/${path.replace('?', '\\?')}`, never)
  }
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Checking your server' })).toBeVisible()
  await expect(page.getByText('Everything is running')).toHaveCount(0)
  expectNoFailures(await cases(page, info, 'dashboard-loading'))
})

test('@fake-only visual: dashboard when the API fails', async ({ page }, info) => {
  test.setTimeout(120_000)
  const paths = ['/api/apps', '/api/updates', '/api/certs', '/api/backups', '/api/activity', '/api/system/schedules', '/api/system/stats', '/api/system/attention']
  await page.route((url) => paths.includes(url.pathname), (route) => route.fulfill({ status: 500, json: { detail: 'The database is locked.' } }))
  await page.goto('/')
  await settle(page)
  await expect(page.getByRole('heading', { name: 'Could not check your server' })).toBeVisible()
  await expect(hero(page).getByRole('button', { name: 'Retry' })).toBeVisible()
  expectNoFailures(await cases(page, info, 'dashboard-error'))
})

// a tile's menu lies over its neighbours; Escape closes it and gives the focus back
test('@fake-only visual: dashboard with an app menu open', async ({ page }, info) => {
  test.setTimeout(120_000)
  await page.goto('/')
  await settle(page)
  const more = page.getByRole('button', { name: /^More for / }).first()
  const menu = page.getByRole('group', { name: /^Actions for / })
  const failures: string[] = []
  await more.click()
  for (const width of WIDTHS) {
    await page.setViewportSize({ width, height: 900 })
    await expect(menu).toBeVisible()
    const box = await menu.boundingBox()
    if (!box || box.x < 0 || box.x + box.width > width) failures.push(`${width}px: the menu leaves the screen (${JSON.stringify(box)})`)
    failures.push(...(await axe(page)).map((f) => `app menu ${width}px: ${f}`))
    await info.attach(`dashboard-menu-${width}.png`, { body: await page.screenshot({ fullPage: true }), contentType: 'image/png' })
  }
  await more.focus()
  await page.keyboard.press('Escape')
  await expect(menu).toHaveCount(0)
  await expect(more).toBeFocused()
  expectNoFailures(failures)
})

test('@fake-only visual: dashboard by stack', async ({ page }, info) => {
  test.setTimeout(120_000)
  await page.goto('/')
  await settle(page)
  await page.getByRole('button', { name: 'By stack' }).click()
  await expect(page.getByRole('list', { name: 'Stacks' })).toBeVisible()
  expectNoFailures(await cases(page, info, 'dashboard-by-stack'))
})

// The attention answer is held back, then released as a quiet host that has notes (the longest quiet lead: the fleet
// sentence plus the "N notes" link). The hero, and the block under it, must not move between loading and loaded at any
// width; the quiet hero must not clip its text or fail axe either.
test('@fake-only visual: the hero holds its height from loading to a quiet answer', async ({ page }, info) => {
  test.setTimeout(120_000) // three widths, three axe scans plus the light one
  let gate: Promise<void> = Promise.resolve()
  await page.route('**/api/system/attention', async (route) => {
    await gate
    await route.fulfill({ json: quiet(3) })
  })
  await pinApps(page, running)
  const panel = page.locator('.dash-hero')
  const measure = () => panel.evaluate((el) => ({
    height: el.getBoundingClientRect().height,
    below: el.nextElementSibling?.getBoundingClientRect().top ?? -1,
  }))
  const failures: string[] = []
  for (const width of WIDTHS) {
    await page.setViewportSize({ width, height: 900 })
    let release = () => {}
    gate = new Promise<void>((resolve) => { release = resolve })
    await page.goto('/')
    await expect(panel).toHaveAttribute('data-state', 'loading')
    await expect(page.getByRole('list', { name: 'Installed apps' })).toBeVisible() // so only the attention answer is still out
    const before = await measure()
    release()
    await expect(panel).toHaveAttribute('data-state', 'quiet')
    await expect(panel.getByRole('link', { name: '3 notes' })).toBeVisible()
    const after = await measure()
    const tag = `hero ${width}px`
    if (before.height !== after.height) failures.push(`${tag}: height ${before.height} loading -> ${after.height} quiet`)
    if (before.below !== after.below) failures.push(`${tag}: the block under the hero moved ${before.below} -> ${after.below}`)
    failures.push(...(await invariants(page, width)).map((f) => `${tag} quiet: ${f}`))
    await info.attach(`dashboard-quiet-${width}.png`, { body: await page.screenshot({ fullPage: true }), contentType: 'image/png' })
    failures.push(...(await axe(page)).map((f) => `${tag} quiet: ${f}`))
  }
  await page.setViewportSize({ width: 1440, height: 900 })
  await setTheme(page, 'light')
  failures.push(...(await axe(page)).map((f) => `hero light quiet: ${f}`))
  expectNoFailures(failures)
})

// the scheduler table lives on the Jobs page now, closed until someone asks for it
test('@fake-only visual: the scheduled tasks on the Jobs page', async ({ page }, info) => {
  test.setTimeout(120_000)
  await page.goto('/jobs')
  await settle(page)
  await page.locator('summary', { hasText: 'Scheduled tasks' }).click()
  await expect(page.getByRole('table', { name: 'Scheduled tasks' })).toBeVisible()
  expectNoFailures(await cases(page, info, 'jobs-scheduled-tasks'))
})
