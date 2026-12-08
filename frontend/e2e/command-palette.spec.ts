import { ADMIN_USER, adminPassword, expect, test } from './fixtures'

test.use({ storageState: { cookies: [], origins: [] } }) // this spec signs in itself

test('the command palette jumps to the doctor page', async ({ page }) => {
  await page.goto('/login')
  await page.getByLabel('Username').fill(ADMIN_USER)
  await page.getByLabel('Password').fill(adminPassword())
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('button', { name: 'Log out' })).toBeVisible()

  await page.keyboard.press('Control+k')
  const palette = page.getByRole('dialog', { name: 'Command palette' })
  await expect(palette).toBeVisible()

  const search = palette.getByRole('combobox', { name: 'Search pages and apps' })
  await search.fill('doctor')
  await search.press('Enter')
  await expect(page.getByRole('heading', { level: 1, name: 'Doctor' })).toBeVisible()
})
