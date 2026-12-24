import type { Page } from '@playwright/test'
import { expect, test } from './fixtures'
import { cases, expectNoFailures, settle } from './visual-helpers'

// The states of the settings pages that the ROUTES table in visual.spec.ts does not open: the add dialogs, a page with
// unsaved changes, and Observe as a hub with agents. Nothing is ever saved: each dialog is closed with Escape.

test.use({ viewport: { width: 1440, height: 900 }, reducedMotion: 'reduce' })

const DIALOGS: [name: string, path: string, button: string, title: string][] = [
  ['settings-add-channel', '/settings/notifications', 'Add channel', 'Add channel'],
  ['settings-add-registry', '/settings/registries', 'Add registry', 'Add registry'],
  ['settings-add-data-source', '/settings/storage', 'Add data source', 'Add data source'],
]

for (const [name, path, button, title] of DIALOGS) {
  test(`@fake-only visual: ${name}`, async ({ page }, info) => {
    test.setTimeout(180_000)
    await page.goto(path)
    await settle(page)
    const failures = await cases(page, info, name, async () => {
      await page.getByRole('button', { name: button }).click()
      await expect(page.getByRole('dialog', { name: title })).toBeVisible()
    })
    expectNoFailures(failures)
  })
}

test('@fake-only visual: the save bar with an unsaved change', async ({ page }, info) => {
  test.setTimeout(180_000)
  await page.goto('/settings/observe')
  await settle(page)
  await page.getByLabel('Keep metrics (days)').fill('45')
  await expect(page.getByText('1 unsaved change')).toBeVisible()
  const failures = await cases(page, info, 'settings-save-bar')
  await page.getByRole('button', { name: 'Discard' }).click()
  await expect(page.getByText('1 unsaved change')).toBeHidden()
  expectNoFailures(failures)
})

const agent = (id: string, name: string, over: Record<string, unknown> = {}) => ({
  agent: { id, name, kind: 'node', site: 'home', ingest_url: null, expected: true, scrape: [], probes: [] },
  live_count: 1, first_push_at: '2026-12-01T03:00:00Z', last_push_at: '2026-12-02T03:00:00Z', last_error: null,
  status: 'ok', healthy: true, facts: null, ...over,
})

/** A hub with two agents and old 1.x credentials; every read is pinned, so nothing depends on the clock's data. */
async function hub(page: Page) {
  const pinned: [string, unknown][] = [
    ['**/api/settings/federation', { values: { role: 'hub', hub_url: null, push_logs: true }, read_only: [], read_only_reasons: {}, own_route: {} }],
    ['**/api/settings/observe', {
      values: { agents: [], agent_silent_s: 180, ingest_hosts: ['ingest.example.com'], retention_metrics_days: null, retention_logs_days: 30 },
      read_only: ['retention_logs_days'], read_only_reasons: { retention_logs_days: 'Set in the environment.' }, own_route: {},
    }],
    ['**/api/observe/push', { role: 'hub', hub_url: null, push_logs: true, token_present: false, receiver_ready: true }],
    ['**/api/observe/agents', [agent('pve-a', 'Node A'), agent('pve-b', 'Node B', { status: 'stale', healthy: false })]],
    ['**/api/observe/legacy', { names: ['old_push_password', 'old_scrape_password'] }],
  ]
  for (const [url, json] of pinned) await page.route(url, (route) => route.fulfill({ json }))
}

test('@fake-only visual: Observe as a hub, and its add dialog', async ({ page }, info) => {
  test.setTimeout(240_000)
  await hub(page)
  await page.goto('/settings/observe')
  await settle(page)
  await expect(page.getByRole('heading', { name: 'Old 1.x credentials' })).toBeVisible()
  const failures = await cases(page, info, 'settings-observe-hub')
  failures.push(...await cases(page, info, 'settings-add-agent', async () => {
    await page.getByRole('button', { name: 'Add agent' }).click()
    await expect(page.getByRole('dialog', { name: 'Add an agent' })).toBeVisible()
  }))
  expectNoFailures(failures)
})

// Controls that show only in a state the fake backend is not in: the reads are pinned, nothing is sent.
const PINNED: [name: string, path: string, reads: [string, unknown][], ready: (page: Page) => Promise<void>][] = [
  ['settings-edge-stopped', '/settings/domain', [
    ['**/api/edge/status', {
      state: 'stopped', reason: null, domain: 'example.com', routed_apps: ['whoami'], external_routes: 1, ports_blocked: true, http_port: 80, https_port: 443,
    }],
  ], (page) => expect(page.getByRole('button', { name: 'Repair edge' })).toBeVisible()],
  ['v1-import-reports', '/system/v1-import', [
    ['**/api/migrate/dry-run', [
      { id: 'r2', generated_at: '2026-12-02T03:00:00Z', v1_version: '1.9.0', blocker_count: 0, source: 'job', can_apply: true, refused_reason: null },
      { id: 'r1', generated_at: '2026-12-01T03:00:00Z', v1_version: '1.9.0', blocker_count: 2, source: 'cli', can_apply: false, refused_reason: 'the report has blockers' },
    ]],
  ], (page) => expect(page.getByRole('radio')).toHaveCount(2)],
  ['app-takeover-undo', '/apps/sonarr', [
    ['**/api/apps/*/takeover', {
      app: 'sonarr', host: 'sonarr.example.com', taken_at: '2026-12-01T03:00:00Z', undo_until: '2026-12-08T03:00:00Z', available: false, refused_reason: 'the takeover is older than 7 days', public: false,
    }],
  ], async (page) => {
    await page.getByRole('tab', { name: 'Actions' }).click()
    await expect(page.getByRole('button', { name: 'Undo takeover' })).toBeVisible()
  }],
]

for (const [name, path, reads, ready] of PINNED) {
  test(`@fake-only visual: ${name}`, async ({ page }, info) => {
    test.setTimeout(180_000)
    for (const [url, json] of reads) await page.route(url, (route) => route.fulfill({ json }))
    await page.goto(path)
    await settle(page)
    await ready(page)
    expectNoFailures(await cases(page, info, name))
  })
}
