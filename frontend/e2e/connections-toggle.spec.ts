import { expect, openApp, test } from './fixtures'

test('qbittorrent link: auto, manual, auto, then re-sync', async ({ page }) => {
  await openApp(page, 'sonarr', 'Connections')
  const row = page.getByRole('listitem', { name: 'sonarr to qbittorrent' })
  const mode = row.getByLabel('Mode of sonarr to qbittorrent')
  await expect(row.getByText('ok', { exact: true })).toBeVisible()
  await expect(mode).toHaveValue('auto')

  const apply = row.getByRole('button', { name: 'Apply: Mode of sonarr to qbittorrent' })
  await mode.selectOption('manual')
  await apply.click()
  await expect(apply).toHaveCount(0)
  await expect(mode).toHaveValue('manual')

  await page.goto('/audit')
  await expect(page.getByRole('cell', { name: /^Link mode: sonarr link\.mode$/ }).first()).toBeVisible()

  await openApp(page, 'sonarr', 'Connections')
  await mode.selectOption('auto')
  await apply.click()
  await expect(apply).toHaveCount(0)
  await expect(mode).toHaveValue('auto')
  await page.getByRole('button', { name: 'Re-sync' }).click()
  await expect(row.getByText('ok', { exact: true })).toBeVisible()
})
