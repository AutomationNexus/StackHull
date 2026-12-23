import { expect, test } from './fixtures'

// Doctor runs the real check registry against the seeded host (tests/e2e/server.py's E2EHost), which
// has no timedatectl, so `os.time_sync` is a deterministic warning with a hint. @fake-only: the host probe and the
// daemon are the fake backend's, not a real Linux host's.
test('@fake-only Doctor runs every check, shows a warning hint, and runs again', async ({ page }) => {
  await page.goto('/system/doctor')
  await expect(page.getByRole('heading', { name: 'Doctor' })).toBeVisible()

  const summary = page.getByText(/^\d+ checks: \d+ ok, \d+ warn, \d+ fail$/)
  await expect(summary).toBeVisible()
  const count = Number((await summary.innerText()).match(/^(\d+) checks/)?.[1])
  expect(count).toBeGreaterThan(0)

  // What needs a look is open at the top; what passed is folded per group.
  await expect(page.getByRole('region', { name: /^Needs a look \(\d+\)$/ })).toBeVisible()
  const warn = page.getByRole('list', { name: 'Failures and warnings' }).getByRole('listitem').filter({ hasText: 'os.time_sync' })
  await expect(warn).toContainText('Warning')
  await expect(warn).toContainText('time synchronisation state unknown')
  await expect(warn).toContainText('install systemd-timesyncd or chrony and check `timedatectl`')
  const passed = page.getByRole('region', { name: /^Passed \(\d+\)$/ })
  await expect(passed.getByRole('listitem').first()).toBeHidden()
  await passed.locator('summary').first().click()
  await expect(passed.getByRole('listitem').first()).toBeVisible()

  const [again] = await Promise.all([
    page.waitForResponse((r) => r.url().endsWith('/api/system/doctor') && r.request().method() === 'POST'),
    page.getByRole('button', { name: 'Run again' }).click(),
  ])
  expect(again.ok()).toBeTruthy()
  await expect(summary).toBeVisible()
})
