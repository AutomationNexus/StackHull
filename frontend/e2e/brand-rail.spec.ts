import { expect, test } from './fixtures'

/*
 * Read-only. On a phone-width viewport the sidebar is the 56 px rail. It keeps the product mark (the label is
 * clipped, not removed), the rail toggle stays reachable under it, and the navigation is still named for the
 * product. Expanding it there is an overlay drawer: full width and usable, but the page never widens past the
 * viewport. The drawer is for the page in view: it never starts open from a saved desktop choice, and Escape, a
 * click outside it and navigation close it.
 */
test.use({ viewport: { width: 390, height: 844 }, reducedMotion: 'reduce' })

test('at 390 px the rail shows the mark, keeps the toggle, and the nav is named StackHull', async ({ page }) => {
  await page.addInitScript(() => window.localStorage.removeItem('hull.nav')) // no saved choice: the viewport decides
  await page.goto('/')
  const rail = page.locator('.app[data-nav="rail"]')
  await expect(rail).toBeVisible()

  const mark = rail.locator('.sidenav .brand-mark')
  await expect(mark).toBeVisible()
  const markBox = await mark.boundingBox()
  expect(markBox?.width).toBeGreaterThanOrEqual(16)

  const toggle = rail.getByRole('button', { name: 'Expand sidebar' })
  await expect(toggle).toBeVisible()
  const toggleBox = await toggle.boundingBox()
  expect(toggleBox && markBox && toggleBox.y >= markBox.y + markBox.height - 1).toBe(true) // under the mark, not over it

  // Both sit inside the 56 px rail.
  const railBox = await rail.locator('.sidenav').boundingBox()
  for (const box of [markBox, toggleBox]) {
    expect(box && railBox && box.x >= railBox.x && box.x + box.width <= railBox.x + railBox.width).toBe(true)
  }

  // The wordmark is clipped to 1 px, but it is still the brand link's text and the nav carries the product name.
  await expect(rail.locator('.sidenav .brand .label')).toHaveText('StackHull')
  await expect(page.getByRole('navigation', { name: /StackHull/ })).toBeVisible()
})

test('expanding the sidebar at 390 px overlays the page without scrolling it sideways', async ({ page }) => {
  await page.addInitScript(() => window.localStorage.removeItem('hull.nav'))
  await page.goto('/')
  const app = page.locator('.app')
  await expect(app).toHaveAttribute('data-nav', 'rail')

  await page.getByRole('button', { name: 'Expand sidebar' }).click()
  await expect(app).toHaveAttribute('data-nav', 'full')

  // The drawer keeps its full width and the page keeps the rail offset: the sidebar overlaps the page instead of
  // widening the grid, so the document stays exactly one viewport wide.
  const side = await page.locator('.app[data-nav="full"] .sidenav').boundingBox()
  expect(side?.width).toBe(224)
  const main = await page.locator('.app-main').boundingBox()
  expect(main?.x).toBe(56)
  const scroll = await page.evaluate(() => [document.documentElement.scrollWidth, document.documentElement.clientWidth])
  expect(scroll).toEqual([390, 390])

  // The drawer stays usable: its own toggle collapses it again.
  await page.getByRole('button', { name: 'Collapse sidebar' }).click()
  await expect(app).toHaveAttribute('data-nav', 'rail')
})

test('a saved expanded sidebar starts as the rail at 390 px and still applies on a wide window', async ({ page }) => {
  await page.addInitScript(() => window.localStorage.setItem('hull.nav', 'full')) // the saved desktop choice
  await page.goto('/')
  const app = page.locator('.app')
  await expect(app).toHaveAttribute('data-nav', 'rail')

  // Opening and closing the drawer here leaves the saved choice alone.
  await page.getByRole('button', { name: 'Expand sidebar' }).click()
  await expect(app).toHaveAttribute('data-nav', 'full')
  await page.getByRole('button', { name: 'Collapse sidebar' }).click()
  expect(await page.evaluate(() => localStorage.getItem('hull.nav'))).toBe('full')

  await page.setViewportSize({ width: 1440, height: 900 })
  await expect(app).toHaveAttribute('data-nav', 'full')
})

test('the 390 px drawer closes on Escape, on a click outside and on navigation', async ({ page }) => {
  await page.addInitScript(() => window.localStorage.removeItem('hull.nav'))
  await page.goto('/')
  const app = page.locator('.app')
  const open = async () => {
    await page.getByRole('button', { name: 'Expand sidebar' }).click()
    await expect(app).toHaveAttribute('data-nav', 'full')
  }

  const drawerNav = page.getByRole('navigation', { name: /StackHull/ })

  // Escape with focus on a link in the drawer: focus returns to the toggle.
  await open()
  await drawerNav.getByRole('link', { name: 'Installed', exact: true }).focus()
  await page.keyboard.press('Escape')
  await expect(app).toHaveAttribute('data-nav', 'rail')
  await expect(page.getByRole('button', { name: 'Expand sidebar' })).toBeFocused()

  // A click in the page's right-hand padding, beside the 224 px drawer, where nothing reacts to it.
  await open()
  await page.mouse.click(386, 600)
  await expect(app).toHaveAttribute('data-nav', 'rail')
  await expect(page).toHaveURL(/\/$/)

  // Following a link in the drawer.
  await open()
  await drawerNav.getByRole('link', { name: 'Installed', exact: true }).click()
  await expect(page).toHaveURL(/\/apps$/)
  await expect(app).toHaveAttribute('data-nav', 'rail')
})
