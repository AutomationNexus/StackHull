import { expect, test } from './fixtures'

// the seeded server holds one active certificate for media.example.com (tests/e2e/server.py
// `seed_ops_rows`). @fake-only: that row and the settings form are the fake backend's, so a real host would
// need a real issuance before the list has anything.
test('@fake-only Domain refuses a bad hostname, then saves a good one from the save bar', async ({ page }) => {
  await page.goto('/settings/domain')
  await expect(page.getByRole('heading', { name: 'Domain', level: 1 })).toBeVisible()

  const host = page.getByRole('textbox', { name: 'Panel host', exact: true })
  await host.fill('bad_host')
  await page.getByRole('button', { name: 'Save', exact: true }).click()
  // The server's validation wording is shown on the page; nothing is saved.
  await expect(page.getByRole('alert').filter({ hasText: /validation failed|invalid edge settings/ }).first()).toBeVisible()
  await expect(page.getByText('Saved.')).toHaveCount(0)

  // A valid hostname saves and reports success.
  await host.fill('hull')
  await page.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(page.getByRole('status').filter({ hasText: 'Saved.' })).toBeVisible()
})

test('@fake-only Certificates lists the seeded certificate, and Domain links to it', async ({ page }) => {
  await page.goto('/settings/domain')
  await page.getByRole('main').getByRole('link', { name: 'Certificates' }).click()
  await expect(page).toHaveURL(/\/settings\/certificates$/)
  await expect(page.getByRole('heading', { name: 'Certificates', level: 1 })).toBeVisible()

  const list = page.getByRole('list', { name: 'Certificates' })
  await expect(list).toContainText('media')
  await expect(list).toContainText('active')
  await expect(list).toContainText('expires 2030-01-02')
  await expect(list).toContainText('days left')
  await expect(list).toContainText('media.example.com')
})
