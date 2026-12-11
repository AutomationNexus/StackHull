import { expect, test } from './fixtures'

/*
 * Read-only. On a phone-width viewport the sidebar is the 56 px rail. It keeps the product mark (the label is
 * clipped, not removed), the rail toggle stays reachable under it, and the navigation is still named for the
 * product. Expanding it there is an overlay drawer: full width and usable, but the page never widens past the
 * viewport.
 */
test.use({ viewport: { width: 390, height: 844 }, reducedMotion: 'reduce' })

test('at 390 px the rail shows the mark, keeps the toggle, and the nav is named StackHull', async ({ page }) => {
  await page.addInitScript(() => window.localStorage.removeItem('cs.nav')) // no saved choice: the viewport decides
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
  await page.addInitScript(() => window.localStorage.removeItem('cs.nav'))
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
