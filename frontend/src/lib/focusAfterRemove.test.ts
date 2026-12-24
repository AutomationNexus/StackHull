import { afterEach, expect, test } from 'vitest'
import { focusAfterRemove } from './focusAfterRemove'

afterEach(() => { document.body.innerHTML = '' })

test.each([
  ['the next row', '<li><button id="x"></button></li><li><button id="n"></button></li>', 'n'],
  ['the row before, from the last one', '<li><button id="p"></button></li><li><button id="x"></button></li>', 'p'],
  ['the fallback, when it was the only one', '<li><button id="x"></button></li>', 'new'],
])('the focus goes to %s', (_name, rows, to) => {
  document.body.innerHTML = `<ul>${rows}</ul><input id="new">`
  focusAfterRemove(document.getElementById('x')!, document.getElementById('new'))
  expect(document.activeElement?.id).toBe(to)
})
