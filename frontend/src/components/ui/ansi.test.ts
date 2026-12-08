import { expect, test } from 'vitest'
import { ansiToText, parseAnsi } from './ansi'

const ESC = '\u001b'
const text = (line: string) => parseAnsi(line).map((s) => s.text).join('')
const classes = (line: string) => parseAnsi(line).flatMap((s) => s.classes)

test('maps the 8 normal foreground colours to a fixed class table', () => {
  expect(parseAnsi(`${ESC}[31mred`)).toEqual([{ text: 'red', classes: ['ansi-fg-1'] }])
  expect(parseAnsi(`${ESC}[30mblack`)).toEqual([{ text: 'black', classes: ['ansi-fg-0'] }])
  expect(parseAnsi(`${ESC}[37mwhite`)).toEqual([{ text: 'white', classes: ['ansi-fg-7'] }])
})

test('maps bright colours 90-97 to ansi-fg-8..15', () => {
  expect(classes(`${ESC}[91mx${ESC}[97my`)).toEqual(['ansi-fg-9', 'ansi-fg-15'])
})

test('bold combines with a colour and 0 / 22 reset it', () => {
  expect(parseAnsi(`${ESC}[1;32mgreen${ESC}[0m plain`)).toEqual([
    { text: 'green', classes: ['ansi-fg-2', 'ansi-bold'] },
    { text: ' plain', classes: [] },
  ])
  expect(classes(`${ESC}[1m${ESC}[31mbold-red${ESC}[22mstill-red${ESC}[39mplain`)).toEqual([
    'ansi-fg-1', 'ansi-bold', 'ansi-fg-1',
  ])
})

test('39 resets only the colour, 0 resets both', () => {
  expect(parseAnsi(`${ESC}[1;31mx${ESC}[39my`)).toEqual([
    { text: 'x', classes: ['ansi-fg-1', 'ansi-bold'] },
    { text: 'y', classes: ['ansi-bold'] },
  ])
})

test('drops 256-colour, truecolour and backgrounds but keeps the text', () => {
  expect(text(`${ESC}[38;5;200mpurple${ESC}[0m ${ESC}[48;2;1;2;3mbackground${ESC}[49m end`)).toBe('purple background end')
  expect(classes(`${ESC}[38;5;200mx`)).toEqual([])
})

test('strips cursor moves, erase, OSC titles, a lone ESC and other C0 controls', () => {
  expect(text(`${ESC}[2K${ESC}[1;1Hx${ESC}[2J${ESC}]0;title${'\u0007'}y`)).toBe('xy')
  expect(text(`a${ESC}`)).toBe('a')
  expect(text('a\u0001b\u0007c\u007fd')).toBe('abcd')
})

test('keeps TAB', () => {
  expect(text('a\tb')).toBe('a\tb')
})

test('colour does not leak across lines: it ends at the line end', () => {
  expect(parseAnsi(`${ESC}[31mred`)).toEqual([{ text: 'red', classes: ['ansi-fg-1'] }])
  expect(parseAnsi('plain')).toEqual([{ text: 'plain', classes: [] }])
})

test('ansiToText is the searchable and downloadable text', () => {
  expect(ansiToText(`${ESC}[32mok${ESC}[0m done`)).toBe('ok done')
})

test('markup in a line stays text; the parser emits no markup', () => {
  expect(ansiToText('<img onerror=x>')).toBe('<img onerror=x>')
  expect(parseAnsi('<b>')).toEqual([{ text: '<b>', classes: [] }])
})
