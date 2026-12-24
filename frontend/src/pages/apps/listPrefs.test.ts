import { afterEach, expect, test, vi } from 'vitest'
import { STORAGE } from '../../lib/naming'
import { readFavourites, readLayout, writeFavourites, writeLayout } from './listPrefs'

afterEach(() => {
  vi.restoreAllMocks()
  window.localStorage.clear()
})

test('the layout and the favourites come back as they were written', () => {
  expect(readLayout()).toBe('list')
  expect(readFavourites()).toEqual([])
  writeLayout('stack')
  writeFavourites(['plex', 'radarr'])
  expect(readLayout()).toBe('stack')
  expect(readFavourites()).toEqual(['plex', 'radarr'])
})

test.each(['{', '7', '{"a":1}'])('an unusable stored value (%s) reads as no favourites', (raw) => {
  window.localStorage.setItem(STORAGE.appFavourites, raw)
  expect(readFavourites()).toEqual([])
})

test('entries that are not ids are dropped', () => {
  window.localStorage.setItem(STORAGE.appFavourites, '["plex", 3, null]')
  expect(readFavourites()).toEqual(['plex'])
})

test('a browser that refuses storage still answers', () => {
  vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => { throw new Error('blocked') })
  vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('blocked') })
  expect(readLayout()).toBe('list')
  expect(readFavourites()).toEqual([])
  expect(() => writeFavourites(['plex'])).not.toThrow()
  expect(() => writeLayout('stack')).not.toThrow()
})
