// v1.5 M4: one sampler run, stored in SQLite, read back by the charts on System → Stats.
import { expect, test } from './fixtures'

test('the stored history charts on Stats after one sampler run', async ({ page }) => {
  await page.goto('/system/stats')
  await expect(page.getByRole('heading', { name: 'Stats', level: 1 })).toBeVisible()

  // Run the sampler through its own schedule route: the action runs inline and queues no job.
  const status = await page.evaluate(async () => {
    const csrf = document.cookie.split('; ').find((c) => c.startsWith('hull_csrf='))?.slice('hull_csrf='.length)
    const r = await fetch('/api/system/schedules/system.stats_sample/run', {
      method: 'POST',
      credentials: 'same-origin',
      headers: csrf ? { 'X-CSRF-Token': decodeURIComponent(csrf) } : {},
    })
    return r.status
  })
  expect(status).toBe(202)

  await page.getByRole('button', { name: 'Refresh' }).click()

  // Per-container history is kept for a day, so the seeded containers give the By app section its series.
  await expect(page.getByRole('heading', { name: 'By app' })).toBeVisible()
  await expect(page.getByRole('combobox', { name: 'App history' })).toBeVisible()
  await expect(page.getByRole('img', { name: /memory: \d+ samples?/ }).first()).toBeVisible()

  // The figures behind the charts are on the page as a table too (the disclosure under each chart).
  await page.getByText('View as a table').first().click()
  await expect(page.getByRole('table', { name: /per sample bucket, UTC/ }).first()).toBeVisible()

  // The range control asks for another window and the panel swaps to that answer.
  await page.getByRole('button', { name: '7 d' }).click()
  await expect(page.getByRole('button', { name: '7 d' })).toHaveAttribute('aria-pressed', 'true')
})
