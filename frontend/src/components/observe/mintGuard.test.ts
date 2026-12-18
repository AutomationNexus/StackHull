import { afterEach, expect, test } from 'vitest'
import { clearMintCutOff, markMintCutOff, mintsCutOff } from './mintGuard'

afterEach(() => { for (const id of mintsCutOff()) clearMintCutOff(id) })

test('it starts empty', () => {
  expect(mintsCutOff()).toEqual([])
})

test('it remembers an agent id once, however often it is marked', () => {
  markMintCutOff('pve-a')
  markMintCutOff('pve-a')
  markMintCutOff('site-b')
  expect(mintsCutOff().sort()).toEqual(['pve-a', 'site-b'])
})

test('clearing one id leaves the others, and clearing an unknown id is harmless', () => {
  markMintCutOff('pve-a')
  markMintCutOff('site-b')
  clearMintCutOff('pve-a')
  clearMintCutOff('nobody')
  expect(mintsCutOff()).toEqual(['site-b'])
})

test('it hands out a copy, so a caller cannot edit the record', () => {
  markMintCutOff('pve-a')
  mintsCutOff().push('forged')
  expect(mintsCutOff()).toEqual(['pve-a'])
})
