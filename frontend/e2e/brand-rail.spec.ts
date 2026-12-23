import { expect, test } from './fixtures'
import { settle } from './visual-helpers'

/*
 * Read-only. On a phone-width viewport the main menu is behind the menu button. The bar keeps the product mark (the
 * name is clipped, not removed) and the button is in reach. The menu is an overlay drawer: full height and usable, but
 * the page never widens past the viewport. It is for the page in view: it never starts open, whatever an older version
 * saved, and Escape, a click outside it and navigation close it.
 */
test.use({ viewport: { width: 390, height: 844 }, reducedMotion: 'reduce' })

test('at 390 px the bar shows the mark and the menu button, and no menu', async ({ page }) => {
  await page.goto('/')
  const bar = page.locator('.deck')
  await expect(bar).toBeVisible()

  const mark = bar.locator('.brand-mark')
  await expect(mark).toBeVisible()
  const markBox = await mark.boundingBox()
  expect(markBox?.width).toBeGreaterThanOrEqual(16)

  const button = bar.getByRole('button', { name: /^Menu/ })
  await expect(button).toBeVisible()
  const buttonBox = await button.boundingBox()
  expect(Math.min(buttonBox?.width ?? 0, buttonBox?.height ?? 0)).toBeGreaterThanOrEqual(40) // a thumb hits it
  expect(buttonBox && markBox && buttonBox.x + buttonBox.width <= markBox.x).toBe(true) // before the mark, not over it

  // Everything in the bar sits inside it, and nothing widens the page.
  const barBox = await bar.boundingBox()
  for (const el of await bar.locator('> *, .deck-actions > *').all()) {
    if (!(await el.isVisible())) continue
    const box = await el.boundingBox()
    expect(box && barBox && box.x >= barBox.x && box.x + box.width <= barBox.x + barBox.width).toBe(true)
  }

  // The name is clipped to 1 px, but it is still the brand's text; the navigation waits in the drawer.
  await expect(bar.locator('.brand .label')).toHaveText('StackHull')
  await expect(page.getByRole('navigation', { name: /StackHull/ })).toBeHidden()
})

test('opening the menu at 390 px overlays the page without scrolling it sideways', async ({ page }) => {
  await page.goto('/')
  await settle(page)
  // Place and width only: the height still changes when a live figure of the page arrives.
  const place = async () => {
    const box = await page.locator('.app-main').boundingBox()
    return [box?.x, box?.y, box?.width]
  }
  const before = await place()
  await page.getByRole('button', { name: /^Menu/ }).click()
  const drawer = page.getByRole('dialog', { name: 'Menu' })
  await expect(drawer).toBeVisible()
  await expect(drawer.getByRole('navigation', { name: 'StackHull main' })).toBeVisible()

  const box = await drawer.boundingBox()
  expect([box?.x, box?.y, box?.height]).toEqual([0, 0, 844])
  expect(box?.width).toBe(300)
  expect(await place()).toEqual(before)
  const scroll = await page.evaluate(() => [document.documentElement.scrollWidth, document.documentElement.clientWidth])
  expect(scroll).toEqual([390, 390])

  await drawer.getByRole('button', { name: 'Close menu' }).click()
  await expect(drawer).toBeHidden()
})

test('the menu starts closed whatever an older version saved, and a wide window shows it in the bar', async ({ page }) => {
  await page.addInitScript(() => window.localStorage.setItem('hull.nav', 'full')) // the old sidebar's saved choice
  await page.goto('/')
  await expect(page.getByRole('button', { name: /^Menu/ })).toBeVisible()
  await expect(page.getByRole('dialog', { name: 'Menu' })).toBeHidden()

  await page.getByRole('button', { name: /^Menu/ }).click()
  await expect(page.getByRole('dialog', { name: 'Menu' })).toBeVisible()
  await page.setViewportSize({ width: 1440, height: 900 }) // the drawer goes away with its button
  await expect(page.getByRole('dialog', { name: 'Menu' })).toBeHidden()
  await expect(page.getByRole('button', { name: /^Menu/ })).toBeHidden()
  await expect(page.locator('.deck').getByRole('navigation', { name: 'StackHull main' })).toBeVisible()
})

test('the 390 px menu closes on Escape, on a click outside and on navigation', async ({ page }) => {
  await page.goto('/')
  const button = page.getByRole('button', { name: /^Menu/ })
  const drawer = page.getByRole('dialog', { name: 'Menu' })
  const open = async () => {
    await button.click()
    await expect(drawer).toBeVisible()
  }

  // Escape with focus on a link in the drawer: focus returns to the menu button.
  await open()
  await drawer.getByRole('link', { name: 'Apps', exact: true }).focus()
  await page.keyboard.press('Escape')
  await expect(drawer).toBeHidden()
  await expect(button).toBeFocused()

  // The Colours dialog is a modal too: closing it returns the focus to the account button.
  const account = page.getByRole('button', { name: /^Account: / })
  await account.click()
  await page.getByRole('button', { name: 'Colours' }).click()
  await expect(page.getByRole('dialog', { name: 'Colours' })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog', { name: 'Colours' })).toBeHidden()
  await expect(account).toBeFocused()

  // A click beside the 300 px drawer.
  await open()
  await page.mouse.click(386, 600)
  await expect(drawer).toBeHidden()
  await expect(page).toHaveURL(/\/$/)

  // Following a link in the drawer.
  await open()
  await drawer.getByRole('link', { name: 'Apps', exact: true }).click()
  await expect(page).toHaveURL(/\/apps$/)
  await expect(drawer).toBeHidden()
})

test('on a wide window the menu and the actions never overlap, with jobs of both kinds and Fleet in the menu', async ({ page }) => {
  await page.route('**/api/system/info', async (route) => {
    const response = await route.fetch()
    await route.fulfill({ response, json: { ...await response.json(), jobs_running: 12, jobs_interrupted: 3 } })
  })
  await page.route('**/api/settings/federation', async (route) => {
    const response = await route.fetch()
    const body = await response.json()
    await route.fulfill({ response, json: { ...body, values: { ...body.values, role: 'hub' } } })
  })
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/')
  const bar = page.locator('.deck')
  const menu = bar.getByRole('navigation', { name: 'StackHull main' })
  await expect(menu.getByRole('link', { name: 'Fleet' })).toBeVisible()
  await expect(bar.getByRole('link', { name: 'Jobs: 12 running, 3 interrupted' })).toBeVisible()

  const tight: string[] = []
  for (const width of [961, 1024, 1240, 1241, 1280, 1366, 1439, 1440, 1920]) {
    await page.setViewportSize({ width, height: 900 })
    await settle(page)
    const gaps = await bar.evaluate((deck) => {
      const box = (el: Element) => el.getBoundingClientRect()
      const parts = [deck.querySelector('.brand')!, ...deck.querySelectorAll(':scope > .mainmenu a'), ...deck.querySelectorAll('.deck-actions > *')]
        .map(box)
      return [parts[0].left - box(deck).left, ...parts.slice(1).map((p, i) => p.left - parts[i].right), box(deck).right - parts.at(-1)!.right]
    })
    if (Math.min(...gaps) < 0) tight.push(`${width} px: ${gaps.map(Math.round).join(' ')}`)
  }
  expect(tight, 'gaps between the parts of the bar, where one is negative').toEqual([])
})
