import { confirmReauth, expect, freshSession, reauthWindowOver, test } from './fixtures'

const WARNING = /reachable from the internet behind its own login only/

// the seeded sonarr has its own login, so it starts with the StackHull sign-in off (and its S23 warning). This turns
// the StackHull sign-in on, then off again (the warning is acknowledged in the dialog, and the request re-authenticates).
test('@fake-only sonarr login: StackHull sign-in on, then off (risk warning, re-auth)', async ({ browser, baseURL }) => {
  test.slow() // two re-auth windows and three page loads, on a machine that may be busy
  const page = await freshSession(browser, baseURL) // empty re-auth window, so the dialog really opens
  await page.goto('/apps/sonarr')
  await page.getByRole('tab', { name: 'Settings' }).click()
  await expect(page.getByLabel('Require StackHull login')).not.toBeChecked()
  await expect(page.getByRole('status').filter({ hasText: WARNING })).toBeVisible()

  await page.getByLabel('Require StackHull login').click()
  await confirmReauth(page)
  await expect(page.getByLabel('Require StackHull login')).toBeChecked()
  await expect(page.getByText(WARNING)).toHaveCount(0)

  await page.goto('/audit')
  await expect(page.getByRole('cell', { name: 'app.auth_mode' }).first()).toBeVisible()
  await reauthWindowOver(page) // so the switch off really asks again

  await page.goto('/apps/sonarr')
  await page.getByRole('tab', { name: 'Settings' }).click()
  await page.getByLabel('Require StackHull login').click()
  await expect(page.getByRole('alert').filter({ hasText: WARNING })).toBeVisible()
  await page.getByRole('button', { name: 'Turn off StackHull login' }).click()
  await confirmReauth(page)
  await expect(page.getByLabel('Require StackHull login')).not.toBeChecked()
  await expect(page.getByRole('status').filter({ hasText: WARNING })).toBeVisible()
  await page.context().close()
})
