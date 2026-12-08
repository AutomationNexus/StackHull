import { expect, test } from 'vitest'
import { tileLink } from './appLink'

const lan = (port: number) => `${window.location.protocol}//${window.location.hostname}:${port}/`

test('a full http or https url is the link, normalised', () => {
  expect(tileLink({ url: 'https://a.example.com' })).toBe('https://a.example.com/')
  expect(tileLink({ url: 'http://a.example.com:8080/x' })).toBe('http://a.example.com:8080/x')
})

test('a url with another scheme is no link', () => {
  expect(tileLink({ url: 'javascript:alert(1)' })).toBeNull()
  expect(tileLink({ url: 'JavaScript:alert(1)' })).toBeNull()
  expect(tileLink({ url: 'data:text/html,x' })).toBeNull()
  expect(tileLink({ url: '/apps/x' })).toBeNull()
})

test('the lan_port link is built from this page, and used when the url is missing or unsafe', () => {
  expect(tileLink({ lan_port: 8080 })).toBe(lan(8080))
  expect(tileLink({ url: null, lan_port: 8080 })).toBe(lan(8080))
  expect(tileLink({ url: 'javascript:alert(1)', lan_port: 8080 })).toBe(lan(8080))
})

test('neither gives null', () => {
  expect(tileLink({})).toBeNull()
  expect(tileLink({ url: '', lan_port: null })).toBeNull()
})
