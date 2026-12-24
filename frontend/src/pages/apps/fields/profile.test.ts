import { expect, test } from 'vitest'
import { asProfile, PROFILES } from './profile'

test('the four profiles, each with a line that says what it does', () => {
  expect(PROFILES.map((p) => p.value)).toEqual(['pinned', 'notify', 'safe', 'manual'])
  for (const p of PROFILES) expect(p.help, p.label).toMatch(/\.$/)
})

test('a known profile passes through; anything else is none, never a guess', () => {
  for (const p of PROFILES) expect(asProfile(p.value)).toBe(p.value)
  for (const v of ['', 'Safe', 'auto', null, undefined]) expect(asProfile(v)).toBeNull()
})
