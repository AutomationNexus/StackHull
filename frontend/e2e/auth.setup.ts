import { test as setup } from '@playwright/test'
import { ADMIN_USER, adminPassword, stateFile, signedIn } from './fixtures'

// One login per seeded instance for the whole run: the limiter allows only a few failures per IP.
// The `visual-login` project logs in to the visual spec's own seeded instance (playwright.config.ts).
setup('log in once', async ({ page }, info) => {
  const visual = info.project.name === 'visual-login'
  const password = visual ? process.env.HULL_E2E_ADMIN_PASSWORD ?? stateFile('visual-seeded', 'e2e-admin-password') : adminPassword()
  await page.goto('/login')
  await page.getByLabel('Username').fill(ADMIN_USER)
  await page.getByLabel('Password').fill(password)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await signedIn(page)
  await page.context().storageState({ path: visual ? 'e2e/.auth/visual.json' : 'e2e/.auth/admin.json' })
})
