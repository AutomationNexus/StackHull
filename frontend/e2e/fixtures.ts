import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { expect, test, type Browser, type Page } from '@playwright/test'

/** Read a secret the test server generated at start (0600 file; never committed, never printed). */
export function stateFile(instance: 'fresh' | 'seeded' | 'visual-seeded', name: string): string {
  const dir = process.env.HULL_E2E_STATE_DIR
  if (!dir) throw new Error('HULL_E2E_STATE_DIR is not set (playwright.config.ts sets it for the local server)')
  return readFileSync(join(dir, instance, name), 'utf8').trim()
}

export const ADMIN_USER = process.env.HULL_E2E_ADMIN_USER ?? 'e2e-admin'
export const adminPassword = () => process.env.HULL_E2E_ADMIN_PASSWORD ?? stateFile('seeded', 'e2e-admin-password')

/** The shell is there, with somebody signed in: the account button carries the name, and "Log out" is in its menu. */
export const signedIn = (page: Page) => expect(page.getByRole('button', { name: /^Account: / })).toBeVisible()

/** Returns when the login form is there: a page change right after the click would cancel the request, and the session
 *  would stay. */
export async function logOut(page: Page) {
  await page.getByRole('button', { name: /^Account: / }).click()
  await page.getByRole('button', { name: 'Log out' }).click()
  await expect(page.getByLabel('Username')).toBeVisible()
}

/** A new login in its own context: its re-auth window is empty, and logging out leaves the shared session alone. */
export async function freshSession(browser: Browser, baseURL: string | undefined): Promise<Page> {
  const context = await browser.newContext({ baseURL, storageState: { cookies: [], origins: [] } })
  const page = await context.newPage()
  await page.goto('/login')
  await page.getByLabel('Username').fill(ADMIN_USER)
  await page.getByLabel('Password').fill(adminPassword())
  await page.getByRole('button', { name: 'Sign in' }).click()
  await signedIn(page)
  await reauthWindowOver(page)
  return page
}

/** Returns when the server says that this session's re-auth window (a few seconds on the seeded server) is over. */
export async function reauthWindowOver(page: Page) {
  await expect.poll(async () => {
    const answer = await page.request.get('/api/auth/session')
    return answer.ok() ? ((await answer.json()) as { reauth_valid_until: string | null }).reauth_valid_until : `status ${answer.status()}`
  }, { timeout: 15_000 }).toBeNull()
}

export async function openApp(page: Page, id: string, tab?: string) {
  await page.goto(`/apps/${id}`)
  if (tab) await page.getByRole('tab', { name: tab }).click()
}

/** Answer the ReauthDialog that a sensitive action opened. */
export async function confirmReauth(page: Page) {
  const dialog = page.getByRole('dialog', { name: 'Confirm your password' })
  await expect(dialog).toBeVisible()
  await dialog.getByLabel('Password').fill(adminPassword())
  await dialog.getByRole('button', { name: 'Confirm' }).click()
  await expect(dialog).toBeHidden()
}

/** Answer the ReauthDialog if the sensitive request just made opened one (the window is only a few seconds). */
export async function reauthIfAsked(page: Page) {
  const dialog = page.getByRole('dialog', { name: 'Confirm your password' })
  if (await dialog.waitFor({ state: 'visible', timeout: 1500 }).then(() => true, () => false)) await confirmReauth(page)
}

/** An absolute POSIX path under the run's temp dir (the server strips the drive letter on Windows). */
export function tempRoot(name: string): string {
  const dir = (process.env.HULL_E2E_STATE_DIR ?? '').split(String.fromCharCode(92)).join('/').replace(/^[A-Za-z]:/, '')
  return `/${dir}/${name}`.replace(/\/+/g, '/')
}
export { expect, test }
