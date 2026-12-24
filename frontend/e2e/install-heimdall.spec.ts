import { expect, openApp, test } from './fixtures'

test('install heimdall from the store, see it healthy, then remove it', async ({ page }) => {
  const listed = page.waitForResponse((r) => r.url().includes('/api/apps?installed=false') && r.ok())
  await page.goto('/store')
  const { apps } = (await (await listed).json()) as { apps: { id: string }[] }
  test.skip(!apps.some((a) => a.id === 'heimdall'), 'heimdall is already installed on this instance')
  const install = page.getByRole('button', { name: /^Install heimdall$/i })
  await install.click()

  const dialog = page.getByRole('dialog', { name: 'Install summary' })
  // the button is on screen without scrolling; the exact lists are one click away
  await expect(dialog.getByRole('button', { name: 'Confirm install' })).toBeInViewport({ ratio: 1 })
  await dialog.getByText('Details', { exact: true }).click()
  for (const h of ['Requires', 'Will connect to', 'Storage', 'Exposure', 'Auth']) {
    await expect(dialog.getByRole('heading', { name: h })).toBeVisible()
  }
  await dialog.getByRole('button', { name: 'Confirm install' }).click()
  await expect(page.getByText('Finished successfully.')).toBeVisible({ timeout: 60_000 })

  await openApp(page, 'heimdall')
  await expect(page.getByRole('listitem').filter({ hasText: 'hull-heimdall: running' })).toBeVisible()
  await expect(page.getByText('Status: active')).toBeVisible()

  await page.getByRole('tab', { name: 'Actions' }).click()
  await page.getByRole('button', { name: 'Remove' }).first().click()
  const remove = page.getByRole('dialog', { name: 'Remove summary' })
  await expect(remove.getByText('Config and data stay.')).toBeVisible()
  await remove.getByRole('button', { name: 'Confirm remove' }).click()
  await expect(page.getByText('Finished successfully.')).toBeVisible({ timeout: 60_000 })
})
