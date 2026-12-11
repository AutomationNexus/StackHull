import { expect, test } from './fixtures'

/*
 * Read-only. On a phone-width viewport the sidebar is the 56 px rail. It keeps the product mark (the label is
 * clipped, not removed), the rail toggle stays reachable under it, and the navigation is still named for the
 * product.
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
