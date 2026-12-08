import { expect, test, vi } from 'vitest'
import { BAD_EVENT_LIMIT, guardedParser, parseEvent } from './sse'

test('parseEvent returns an object that has a string type', () => {
  expect(parseEvent('{"type":"log","line":"x"}')).toEqual({ type: 'log', line: 'x' })
})

test.each([
  ['', 'empty'],
  ['{"type":"log"', 'cut off'],
  ['not json', 'not json'],
  ['null', 'null'],
  ['42', 'a number'],
  ['"log"', 'a string'],
  ['[{"type":"log"}]', 'an array'],
  ['{"line":"x"}', 'no type'],
  ['{"type":7}', 'a type that is not a string'],
])('parseEvent skips %j (%s)', (data) => {
  expect(parseEvent(data)).toBeNull()
})

test('parseEvent skips a message that has no data at all', () => {
  expect(parseEvent(undefined as unknown as string)).toBeNull()
})

test('guardedParser gives up once, on the third bad event in a row', () => {
  const giveUp = vi.fn()
  const parse = guardedParser(giveUp)
  expect(BAD_EVENT_LIMIT).toBe(3)
  expect(parse('x')).toBeNull()
  expect(parse('{')).toBeNull()
  expect(giveUp).not.toHaveBeenCalled()
  expect(parse('[]')).toBeNull()
  expect(giveUp).toHaveBeenCalledOnce()
  expect(parse('x')).toBeNull() // a fourth does not call it again
  expect(giveUp).toHaveBeenCalledOnce()
})

test('a good event resets the count', () => {
  const giveUp = vi.fn()
  const parse = guardedParser(giveUp)
  parse('x')
  parse('x')
  expect(parse('{"type":"log"}')).toEqual({ type: 'log' })
  parse('x')
  parse('x')
  expect(giveUp).not.toHaveBeenCalled()
  parse('x')
  expect(giveUp).toHaveBeenCalledOnce()
})

test.each([
  ['{"type":"log","line":42}', 'a numeric line'],
  ['{"type":"log","line":null}', 'a null line'],
  ['{"type":"log","line":{}}', 'an object line'],
  ['{"type":"log","line":[]}', 'an array line'],
  ['{"type":"log","message":[]}', 'an array message'],
  ['{"type":"end","message":7}', 'a numeric message'],
])('parseEvent skips a frame with a non-string text field: %j (%s)', (data) => {
  expect(parseEvent(data)).toBeNull()
})

test('parseEvent still accepts a string line and an absent text field', () => {
  expect(parseEvent('{"type":"log","line":"x","message":"m"}')).toEqual({ type: 'log', line: 'x', message: 'm' })
  expect(parseEvent('{"type":"end"}')).toEqual({ type: 'end' })
})

test('a non-string text field counts toward the malformed-frame guard', () => {
  const giveUp = vi.fn()
  const parse = guardedParser(giveUp)
  parse('{"type":"log","line":42}')
  parse('{"type":"log","line":null}')
  expect(giveUp).not.toHaveBeenCalled()
  parse('{"type":"log","message":{}}')
  expect(giveUp).toHaveBeenCalledOnce()
  expect(parse('{"type":"log","line":"ok"}')).toEqual({ type: 'log', line: 'ok' })
})
