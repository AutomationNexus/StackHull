import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { NAV } from '../../nav'
import { res, sent, sentCount, stubFetch } from '../../test/helpers'
import { renderAt } from '../../test/render'
import { General } from './General'

beforeEach(() => { document.cookie = 'hull_csrf=tok' })
afterEach(() => vi.unstubAllGlobals())

const settings = (timezone = 'Europe/Berlin', over = {}) => res({
  values: { timezone }, read_only: [], read_only_reasons: {}, own_route: {}, ...over,
})
const open = () => renderAt(<General />, '/settings/general')

test('the nav has a General entry, first among the settings pages', () => {
  expect(NAV).toContainEqual({ path: '/settings/general', label: 'General', section: 'Settings' })
  expect(NAV.find((n) => n.section === 'Settings' && n.path !== '/settings')).toEqual({ path: '/settings/general', label: 'General', section: 'Settings' })
})

test('the stored time zone is shown', async () => {
  stubFetch({ 'GET /api/settings/general': settings() })
  open()
  expect(await screen.findByRole('textbox', { name: 'Time zone' })).toHaveValue('Europe/Berlin')
})

test('Save sends the edited zone and reloads', async () => {
  const f = stubFetch({
    'GET /api/settings/general': settings(),
    'PUT /api/settings/general': settings('America/New_York'),
  })
  open()
  const input = await screen.findByRole('textbox', { name: 'Time zone' })
  await userEvent.clear(input)
  await userEvent.type(input, 'America/New_York')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByText('Saved.')).toBeInTheDocument()
  expect(JSON.parse(sent(f, 'PUT /api/settings/general')?.body as string)).toEqual({ timezone: 'America/New_York' })
  await waitFor(() => expect(sentCount(f, 'GET /api/settings/general')).toBe(2))
})

test('a refused zone shows the API field error at the input', async () => {
  stubFetch({
    'GET /api/settings/general': settings(),
    'PUT /api/settings/general': res({
      code: 'validation_error', message: 'invalid general settings',
      detail: { errors: [{ loc: ['body', 'timezone'], msg: 'not a known time zone', type: 'value_error' }] },
    }, 422),
  })
  open()
  const input = await screen.findByRole('textbox', { name: 'Time zone' })
  await userEvent.clear(input)
  await userEvent.type(input, 'Mars/Olympus')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByText('not a known time zone')).toBeInTheDocument()
  expect(input).toHaveAttribute('aria-invalid', 'true')
  expect(input).toHaveAccessibleDescription(/not a known time zone/)
  // in the section and, with its name, in the save bar
  expect(screen.getByText('invalid general settings')).toBeInTheDocument()
  expect(screen.getByText('Could not save Defaults: invalid general settings.')).toBeInTheDocument()
  expect(screen.queryByText('Saved.')).not.toBeInTheDocument()
})

test('a zone the API has locked is text with the reason, and nothing can be saved', async () => {
  stubFetch({ 'GET /api/settings/general': settings('Europe/Berlin', { read_only: ['timezone'], read_only_reasons: { timezone: 'Set on the host.' } }) })
  open()
  const zone = await screen.findByRole('group', { name: 'Time zone' })
  expect(zone).toHaveTextContent('Europe/Berlin')
  expect(zone).toHaveAccessibleDescription('Set on the host.')
  expect(screen.queryByRole('button', { name: 'Save' })).not.toBeInTheDocument()
})
