import { expect, openApp, test } from './fixtures'

interface StackList {
  stacks: { id: string; members: { id: string; name: string; installed: boolean }[] }[]
}

test('install the Management stack down to heimdall, follow its plan, see it on Installed, then remove it', async ({ page }) => {
  const listed = page.waitForResponse((r) => new URL(r.url()).pathname === '/api/stacks' && r.ok())
  await page.goto('/store')
  const manage = ((await (await listed).json()) as StackList).stacks.find((s) => s.id === 'manage')
  test.skip(!manage, 'this instance has no Management stack')
  test.skip(manage?.members.some((m) => m.id === 'heimdall' && m.installed), 'heimdall is already installed on this instance')

  await page.getByRole('button', { name: 'Install stack… Management' }).click()
  const dialog = page.getByRole('dialog', { name: 'Install Management' })
  await expect(dialog.getByRole('heading', { name: 'Install Management' })).toBeVisible()
  // the core app starts ticked; untick every other app of the stack so exactly heimdall is installed
  await expect(dialog.getByRole('checkbox', { name: /^heimdall$/i })).toBeChecked()
  for (const m of manage?.members ?? []) {
    if (m.id !== 'heimdall' && !m.installed) await dialog.getByRole('checkbox', { name: m.name, exact: true }).uncheck()
  }
  await dialog.getByRole('button', { name: 'Install 1 app' }).click()

  // the dialog hands over to the plan banner, which follows /api/stacks/plan until the app is installed
  const banner = page.getByRole('region', { name: 'Management install' })
  await expect(banner.getByRole('list', { name: 'Install plan' })).toBeVisible()
  await expect(banner.getByText('All selected apps are installed.')).toBeVisible({ timeout: 60_000 })
  await expect(banner.getByRole('listitem').filter({ hasText: /heimdall/i })).toHaveAttribute('data-status', 'succeeded')
  await banner.getByRole('button', { name: 'Dismiss' }).click()
  await expect(banner).toBeHidden()

  // the Installed page lists it under its stack with the roll-up; this browser remembers the layout
  await page.goto('/apps')
  await page.getByRole('button', { name: 'By stack' }).click()
  await expect(page.getByRole('region', { name: 'Management' }).getByText(/^1 of \d+ installed/)).toBeVisible()
  await openApp(page, 'heimdall')
  await expect(page.getByText('Status: active')).toBeVisible()
  await expect(page.getByText('Management', { exact: true }).first()).toBeVisible() // the Stack line, not the id

  await page.goto('/apps')
  await page.getByRole('button', { name: /^Actions for heimdall$/i }).click()
  await page.getByRole('button', { name: /^Remove… heimdall$/i }).click()
  const remove = page.getByRole('dialog', { name: 'Remove summary' })
  await expect(remove.getByText('Config and data stay.')).toBeVisible()
  await remove.getByRole('button', { name: 'Confirm remove' }).click()
  await expect(page.getByText('Finished successfully.')).toBeVisible({ timeout: 60_000 })
})
