import { afterEach, expect, test } from 'vitest'
import { reveal } from './reveal'

afterEach(() => { document.body.innerHTML = '' })

test('opens what is closed around it and focuses the first invalid control', () => {
  document.body.innerHTML = '<details><summary>A</summary><details><summary>B</summary><section id="s"><input id="one"><input id="two" aria-invalid="true"></section></details></details>'
  expect(reveal('s')).toBe(true)
  expect([...document.querySelectorAll('details')].every((d) => d.open)).toBe(true)
  expect(document.activeElement?.id).toBe('two')
})

test('else the control itself, or the first one that can take the focus', () => {
  document.body.innerHTML = '<input id="c"><div id="d"><input disabled><button id="b">x</button></div>'
  reveal('c')
  expect(document.activeElement?.id).toBe('c')
  reveal('d')
  expect(document.activeElement?.id).toBe('b')
})

test('says so when there is no such place', () => expect(reveal('gone')).toBe(false))
