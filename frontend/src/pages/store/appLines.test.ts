import { existsSync, readdirSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { expect, test } from 'vitest'
import { appLine, describedApps } from './appLines'

const APPS = join(dirname(fileURLToPath(import.meta.url)), '..', '..', '..', '..', 'src', 'stackhull', 'apps')
/** The app ids this repository ships: one folder with an app.yml each. Traefik is built in and never in the Store. */
const bundled = readdirSync(APPS, { withFileTypes: true })
  .filter((d) => d.isDirectory() && existsSync(join(APPS, d.name, 'app.yml'))).map((d) => d.name).filter((id) => id !== 'traefik')

test('every bundled app has a line, and no line is left for an app that is gone', () => {
  expect(bundled.length).toBeGreaterThan(40) // a guard that sees no apps must not pass
  expect(describedApps().sort()).toEqual([...bundled].sort())
})

test('a line is one short sentence part that fits a card', () => {
  for (const id of describedApps()) {
    const line = appLine(id) as string
    expect(line.length, id).toBeLessThanOrEqual(60)
    expect(line, id).toMatch(/^[A-Z].*[^.\s]$/)
  }
})

test('an app this build does not know has no line, whatever its name', () => {
  expect(appLine('custom-demo')).toBeUndefined()
  expect(appLine('constructor')).toBeUndefined()
})
