import { expect, test } from 'vitest'
import { markUnsaved, unsavedMessage } from './unsaved'

test('the newest message counts, and taking one back leaves the other', () => {
  expect(unsavedMessage()).toBeUndefined()
  const first = markUnsaved('1 change')
  const second = markUnsaved('2 changes')
  expect(unsavedMessage()).toBe('2 changes')
  first()
  expect(unsavedMessage()).toBe('2 changes')
  second()
  expect(unsavedMessage()).toBeUndefined()
})
