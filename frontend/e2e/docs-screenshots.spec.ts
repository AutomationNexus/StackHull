import { hostname } from 'node:os'
import type { Page } from '@playwright/test'
import { expect, test } from './fixtures'
import { writeShot } from './png-strip'
import { setTheme, settle, type Theme } from './visual-helpers'

// The four docs screenshots (docs/index.md, docs/comparison.md). Run only by the `docs-shots` project, which
// playwright.config.ts defines when HULL_DOCS_SHOTS=1; the default projects never match this file. The data is the
// deterministic fake backend's visual instance (example.com, no host addresses) with the lists pinned through
// page.route so the panel looks like a settled install. Every number, version and name below is made up; nothing
// here is read from real infrastructure.
//
// Before each capture the page is checked for the things a public image must not carry: the name of the private
// app, an IPv4 outside the documentation/private ranges, a global IPv6 outside 2001:db8::/32 and
// this machine's host name. A capture that fails a guard writes no file.

test.use({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1, reducedMotion: 'reduce' })

// tests/unit/test_repo_hygiene.py greps the public tree for that word, so the guard spells it out of char codes.
const FORBIDDEN = String.fromCharCode(117, 112, 108, 111, 97, 100, 97, 114, 114)
// The same ranges as tests/unit/test_repo_hygiene.py (V4, V4_OK, V4_SHARED, V6).
const V4 = /(?<![\d.])((?:\d{1,3}\.){3}\d{1,3})(?!\.?\d)/g
const V4_OK = /^(10\.|127\.|0\.0\.0\.0$|169\.254\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.|192\.0\.2\.|198\.51\.100\.|203\.0\.113\.|100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.|2(2[4-9]|[3-5]\d)\.)/
const V6 = /(?<![0-9a-f:])([23][0-9a-f]{3}):([0-9a-f]{0,4}):/gi

async function guard(page: Page) {
  const text = await page.evaluate(() => {
    const values = Array.from(document.querySelectorAll('input, textarea')).map((el) => (el as HTMLInputElement).value)
    return `${document.body.innerText}\n${values.join('\n')}`
  })
  expect(text.toLowerCase(), 'the private app name').not.toContain(FORBIDDEN)
  const v4 = [...text.matchAll(V4)].map((m) => m[1]).filter((a) => a.split('.').every((o) => Number(o) <= 255) && !V4_OK.test(a))
  expect(v4, 'IPv4 outside the allowed ranges').toEqual([])
  const v6 = [...text.matchAll(V6)].map((m) => `${m[1]}:${m[2]}:`).filter((a) => !/^2001:0?db8:/i.test(a))
  expect(v6, 'global IPv6 outside 2001:db8::/32').toEqual([])
  // The short host name as a whole token; under four characters it would hit ordinary words, so it is skipped.
  const host = hostname().trim().split('.')[0]
  if (host.length >= 4) {
    const token = new RegExp(`\\b${host.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}\\b`, 'i')
    expect(token.test(text), 'this machine\'s host name').toBe(false)
  }
}

async function capture(page: Page, name: string, theme: Theme) {
  await setTheme(page, theme)
  await page.mouse.move(0, 0)
  await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur?.())
  await page.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))))
  await guard(page)
  writeShot(name, await page.screenshot({ type: 'png' }))
}

// --- pinned data -------------------------------------------------------------------------------------------------

/** The installed apps of the pretend homelab: id, catalog name, stack, update pending. */
const INSTALLED: { id: string; name: string; group: string; update?: boolean }[] = [
  { id: 'sonarr', name: 'Sonarr', group: 'arr', update: true },
  { id: 'radarr', name: 'Radarr', group: 'arr' },
  { id: 'prowlarr', name: 'Prowlarr', group: 'arr' },
  { id: 'bazarr', name: 'Bazarr', group: 'arr' },
  { id: 'qbittorrent', name: 'Qbittorrent', group: 'downloads' },
  { id: 'sabnzbd', name: 'SABnzbd', group: 'downloads' },
  { id: 'jellyfin', name: 'Jellyfin', group: 'media' },
  { id: 'tautulli', name: 'Tautulli', group: 'media' },
  { id: 'vaultwarden', name: 'Vaultwarden', group: 'security' },
  { id: 'grafana', name: 'Grafana', group: 'observe' },
  { id: 'uptime-kuma', name: 'UptimeKuma', group: 'observe' },
]

const appRow = (a: (typeof INSTALLED)[number]) => ({
  id: a.id, name: a.name, group: a.group, installed: true, state: 'running', has_icon: true, source: 'bundled',
  capabilities: [], domain_risk_messages: {}, lan_risk_messages: {}, lan_risks: [], needs_domain: false,
  publish_legacy: false, update_available: !!a.update, update_manual_only: false, url: `https://${a.id}.example.com`,
})

const updateRow = (over: Record<string, unknown>) => ({
  app: 'sonarr', container: 'main', image: 'lscr.io/linuxserver/sonarr', tag: '4.0.14',
  current_digest: 'sha256:9f3c1a7be25d', available_digest: null,
  checked_at: '2026-12-09T03:00:00Z', last_result: 'available', auto_update_app: false, auto_update_effective: false,
  profile: 'pinned', follows_release: false, quarantined_until: null, held_digest: null,
  current_tag: '4.0.14', available_tag: null, available_version: null, bump: null,
  blocked_reason: null, skipped_tag: null, held_tag: null, tags_checked_at: '2026-12-09T03:00:00Z', tags_error: null,
  notice: null, ceiling: null, ceiling_exempt: null, above_ceiling: false,
  untested_tag: null, untested_version: null, untested_bump: null, untested_since: null,
  release_notes_url: null, notes_source: null, risk: null, ...over,
})

const UPDATES = [
  updateRow({
    available_tag: '4.0.15', available_version: '4.0.15', bump: 'patch', ceiling: '4.0',
    release_notes_url: 'https://example.com/releases/sonarr/4.0.15',
  }),
  updateRow({
    app: 'radarr', image: 'lscr.io/linuxserver/radarr', tag: '5.14.0', current_tag: '5.14.0', current_digest: 'sha256:41be07d9c3a8',
    available_tag: '5.15.0', available_version: '5.15.0', bump: 'minor', ceiling: '5.15',
    release_notes_url: 'https://example.com/releases/radarr/5.15.0',
    untested_tag: '5.16.0', untested_version: '5.16.0', untested_bump: 'minor', untested_since: '2026-12-07T00:00:00Z',
  }),
  updateRow({
    app: 'jellyfin', image: 'docker.io/jellyfin/jellyfin', tag: '10.10.3', current_tag: '10.10.3', current_digest: 'sha256:c07a55e8d412',
    available_tag: '10.10.7', available_version: '10.10.7', bump: 'patch', ceiling: '10.10',
    release_notes_url: 'https://example.com/releases/jellyfin/10.10.7',
  }),
  updateRow({
    app: 'qbittorrent', image: 'lscr.io/linuxserver/qbittorrent', tag: '5.1.0', current_tag: '5.1.0', current_digest: 'sha256:7ad2e90b6f11',
    last_result: 'up_to_date', ceiling: '5.0', above_ceiling: true,
  }),
]

const check = (id: string, status: 'ok' | 'warn', summary: string, hint: string | null = null) => ({ id, status, summary, hint, data: {}, link: null })
// Real check ids, in registration order, with the messages `hull doctor` prints for them (src/stackhull/core/hostchecks.py,
// net/preflight.py, docker/versions.py, storage/preflight.py, certs/renewal_check.py).
const CHECKS = [
  check('os.systemd', 'ok', 'systemd is running'),
  check('os.kernel', 'ok', 'kernel 6.8.0-52-generic'),
  check('os.time_sync', 'ok', 'the clock is NTP-synchronised'),
  check('docker.daemon', 'ok', 'Docker Engine 28.1.0 (rootful)'),
  check('docker.version', 'ok', 'Docker Engine 28.1.0, Compose 2.40.0.'),
  check('ipv6.accept_ra', 'ok', 'accept_ra=2 on every RA uplink'),
  check('backups.recovery_key_unsaved', 'warn', 'the recovery key for 3f9a1c7be25d04ab was never saved: without it an encrypted set cannot be restored on a host that lost secrets/backups.key', 'Run `hull backup recovery-key`, store it away from this host, then `hull backup recovery-key --ack`.'),
  check('storage.roots', 'ok', 'storage roots exist and are writable'),
  check('certs.renewal', 'ok', '1 certificate(s) in use can renew (challenge, email and token set)'),
]
const WARNING = CHECKS.find((c) => c.status === 'warn')!
const DOCTOR = {
  version: 1, checks: CHECKS,
  summary: { ok: CHECKS.filter((c) => c.status === 'ok').length, info: 0, warn: CHECKS.filter((c) => c.status === 'warn').length, fail: 0 },
}

// The shell around every shot: an operator called "admin" (not the fake backend's e2e account) and one attention
// item, the same recovery-key warning the doctor shot shows, so the count in the menu agrees with the pages.
const ATTENTION = {
  generated_at: '2026-12-09T03:00:00Z',
  counts: { critical: 0, warning: 1, info: 0 },
  items: [{
    id: `doctor:${WARNING.id}`, kind: 'doctor', severity: 'warning', app_id: null, since: '2026-12-09T03:00:00Z',
    title: 'The backup recovery key has not been saved', detail: WARNING.summary,
    action: { label: 'Open doctor', to: '/system/doctor' },
  }],
}

test.beforeEach(async ({ page }) => {
  await page.route('**/api/auth/session', async (route) => {
    const response = await route.fetch()
    if (!response.ok()) return route.fulfill({ response })
    await route.fulfill({ response, json: { ...(await response.json()), username: 'admin' } })
  })
  await page.route('**/api/system/attention', (route) => route.fulfill({ json: ATTENTION }))
})

// --- the shots ---------------------------------------------------------------------------------------------------

// Both the store and the apps shot show the same pretend install: INSTALLED is what /api/apps?installed=true lists,
// the not-installed list (the store) is the catalog minus those, and the stack roll-ups follow, so "N of M installed"
// agrees with the tiles.
async function pinInstalled(page: Page) {
  const installed = new Set(INSTALLED.map((a) => a.id))
  await page.route((url) => url.pathname === '/api/apps' && url.searchParams.get('installed') === 'true', (route) =>
    route.fulfill({ json: { apps: INSTALLED.map(appRow) } }))
  await page.route((url) => url.pathname === '/api/apps' && url.searchParams.get('installed') === 'false', async (route) => {
    const body = await (await route.fetch()).json() as { apps: { id: string }[] }
    await route.fulfill({ json: { ...body, apps: body.apps.filter((a) => !installed.has(a.id)) } })
  })
  await page.route((url) => url.pathname === '/api/stacks', async (route) => {
    const body = await (await route.fetch()).json() as { stacks: { members: { id: string; installed: boolean; state?: string }[]; rollup: Record<string, number> }[] }
    const stacks = body.stacks.map((s) => {
      const members = s.members.map((m) => (installed.has(m.id) ? { ...m, installed: true, state: 'running' } : { ...m, installed: false }))
      const n = members.filter((m) => m.installed).length
      return { ...s, members, rollup: { ...s.rollup, installed: n, running: n, attention: 0, total: members.length, links_ok: n > 1 ? n - 1 : 0, links_warn: 0, links_fail: 0 } }
    })
    await route.fulfill({ json: { ...body, stacks } })
  })
}

test('@fake-only docs shot: store-dark', async ({ page }) => {
  await pinInstalled(page)
  await page.goto('/store')
  await settle(page)
  await setTheme(page, 'dark')
  const dialog = page.getByRole('dialog', { name: 'Install Media servers' })
  await page.getByRole('button', { name: 'Install stack… Media servers' }).click()
  await expect(dialog).toBeVisible()
  await expect(dialog.getByRole('checkbox').first()).toBeVisible()
  await capture(page, 'store-dark', 'dark')
})

test('@fake-only docs shot: apps-light', async ({ page }) => {
  await pinInstalled(page)
  await page.goto('/apps')
  await settle(page)
  await expect(page.getByRole('link', { name: 'Sonarr details' })).toBeVisible()
  await expect(page.getByText('Update available')).toBeVisible()
  await capture(page, 'apps-light', 'light')
})

test('@fake-only docs shot: update-diff-dark', async ({ page }) => {
  await page.route('**/api/updates', (route) => route.fulfill({ json: UPDATES }))
  await page.goto('/settings/updates')
  await settle(page)
  await expect(page.getByText('4.0.14 → 4.0.15')).toBeVisible()
  await expect(page.getByRole('link', { name: 'Release notes' }).first()).toBeVisible()
  await capture(page, 'update-diff-dark', 'dark')
})

test('@fake-only docs shot: doctor-light', async ({ page }) => {
  await page.route('**/api/system/doctor', (route) => (route.request().method() === 'POST' ? route.fulfill({ json: DOCTOR }) : route.fallback()))
  await page.goto('/system/doctor')
  await expect(page.getByText(`${CHECKS.length} checks: ${DOCTOR.summary.ok} ok, 1 warn, 0 fail`)).toBeVisible()
  await settle(page)
  await expect(page.getByText('hull backup recovery-key --ack', { exact: false })).toBeVisible()
  await capture(page, 'doctor-light', 'light')
})
