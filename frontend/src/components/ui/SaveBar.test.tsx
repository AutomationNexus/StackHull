import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { Link } from 'react-router'
import { afterEach, expect, test, vi } from 'vitest'
import { ApiError } from '../../api/client'
import { useSettingsForm } from '../../hooks/useSettingsForm'
import { renderInDataRouter } from '../../test/dataRouter'
import { Disclosure } from './Disclosure'
import { Input } from './Field'
import { SaveBar, SettingsForm } from './SaveBar'
import { SettingRow } from './SettingRow'

afterEach(() => vi.useRealTimers())

function Page({ save, plain = false }: { save: () => Promise<void>; plain?: boolean }) {
  const [saved] = useState({ zone: 'UTC', port: '80' })
  const form = useSettingsForm({
    saved, sections: [{ id: 'basics', label: 'Basics', keys: ['zone', 'port'], save, consequence: 'Restarts Traefik.' }],
  })
  const fields = (
    <>
      <SettingRow label="Time zone" {...form.row('zone')}><Input value={form.values.zone} onChange={(e) => form.set('zone', e.target.value)} /></SettingRow>
      <Disclosure title="More">
        <SettingRow label="Port" id="port"><Input required value={form.values.port} onChange={(e) => form.set('port', e.target.value)} /></SettingRow>
      </Disclosure>
      <Link to="/other">Other page</Link>
      <Link to="/page?tab=2">Second tab</Link>
      <Link to="/login">Sign in again</Link>
    </>
  )
  return plain ? <>{fields}<SaveBar form={form} /></> : <SettingsForm form={form} label="Example">{fields}</SettingsForm>
}

const bar = () => screen.queryByRole('group', { name: 'Unsaved changes' })

test('there is no bar until something changed; then it counts and says what saving does', async () => {
  render(<Bare save={async () => {}} />)
  expect(bar()).toBeNull()
  await userEvent.type(screen.getByLabelText('Time zone'), '+1')
  expect(bar()).toHaveTextContent('1 unsaved change')
  expect(bar()).toHaveTextContent('Restarts Traefik.')
  expect(screen.getByText('Changed')).toBeVisible()
  await userEvent.click(screen.getByRole('button', { name: 'Discard' }))
  expect(bar()).toBeNull()
  expect(screen.getByLabelText('Time zone')).toHaveValue('UTC')
})

/** Without a router at all the bar still works: only the guard on links is missing. */
function Bare({ save }: { save: () => Promise<void> }) {
  const [saved] = useState({ zone: 'UTC' })
  const form = useSettingsForm({ saved, sections: [{ id: 'b', label: 'Basics', keys: ['zone'], save, consequence: 'Restarts Traefik.' }] })
  return (
    <>
      <SettingRow label="Time zone" {...form.row('zone')}><Input value={form.values.zone} onChange={(e) => form.set('zone', e.target.value)} /></SettingRow>
      <SaveBar form={form} />
    </>
  )
}

test('Enter in a field saves; the outcome is said and leaves after a moment', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime })
  const save = vi.fn().mockResolvedValue(undefined)
  renderInDataRouter(<Page save={save} />)
  await user.type(screen.getByLabelText('Time zone'), '+1{Enter}')
  expect(save).toHaveBeenCalledTimes(1)
  expect(await screen.findByText('Saved.')).toBeVisible()
  expect(bar()).toBeNull()
  act(() => vi.advanceTimersByTime(7000))
  expect(screen.queryByText('Saved.')).toBeNull()
})

test('a refused save keeps the bar, says why, and still says what saving does', async () => {
  renderInDataRouter(<Page plain save={async () => { throw new Error('x') }} />)
  await userEvent.type(screen.getByLabelText('Time zone'), '+1')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Could not save Basics: Request failed.')
  expect(bar()).toHaveTextContent('1 unsaved change')
  expect(bar()).toHaveTextContent('Restarts Traefik.')
})

test('after a refused save a whole new value can be typed into the refused field', async () => {
  function Hub() {
    const [saved] = useState({ name: 'hub', url: '' })
    const save = async () => { throw new ApiError(422, 'validation', 'Check the values', { errors: [{ loc: ['body', 'url'], msg: 'Enter a full address' }] }) }
    const form = useSettingsForm({ saved, sections: [{ id: 'hub', label: 'Hub', keys: ['name', 'url'], save }] })
    return (
      <SettingsForm form={form} label="Hub">
        <section id="hub">
          <SettingRow label="Name" {...form.row('name')}><Input value={form.values.name} onChange={(e) => form.set('name', e.target.value)} /></SettingRow>
          <SettingRow label="Address" {...form.row('url')}><Input value={form.values.url} onChange={(e) => form.set('url', e.target.value)} /></SettingRow>
        </section>
      </SettingsForm>
    )
  }
  renderInDataRouter(<Hub />)
  await userEvent.type(screen.getByLabelText('Address'), 'x{Enter}')
  expect(await screen.findByText('Enter a full address')).toBeVisible()
  expect(screen.getByLabelText('Address')).toHaveFocus() // the refused field, not the first one of the section
  await userEvent.clear(screen.getByLabelText('Address'))
  await userEvent.keyboard('https://hub.example.com')
  expect(screen.getByLabelText('Address')).toHaveValue('https://hub.example.com')
  expect(screen.getByLabelText('Name')).toHaveValue('hub')
})

test('a field the browser refuses inside a closed part is opened and focused, and nothing is sent', async () => {
  const save = vi.fn()
  renderInDataRouter(<Page save={save} />)
  await userEvent.clear(screen.getByLabelText('Port'))
  screen.getByText('More').closest('details')!.open = false
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(save).not.toHaveBeenCalled()
  expect(screen.getByText('More').closest('details')).toHaveAttribute('open')
  expect(screen.getByLabelText('Port')).toHaveFocus()
})

test('leaving with edits asks; staying keeps them, leaving drops them', async () => {
  renderInDataRouter(<Page save={async () => {}} />)
  await userEvent.type(screen.getByLabelText('Time zone'), '+1')
  await userEvent.click(screen.getByRole('link', { name: 'Other page' }))
  const ask = await screen.findByRole('dialog', { name: 'Leave without saving?' })
  expect(ask).toHaveTextContent('You have 1 unsaved change on this page.')
  await userEvent.click(screen.getByRole('button', { name: 'Stay here' }))
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(screen.getByLabelText('Time zone')).toHaveValue('UTC+1')
  await userEvent.click(screen.getByRole('link', { name: 'Other page' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Discard and leave' }))
  expect(await screen.findByTestId('where')).toHaveTextContent('/other')
})

test('a clean page, a change of the query and the sign-in page are never held back', async () => {
  const { router, unmount } = renderInDataRouter(<Page save={async () => {}} />)
  await userEvent.type(screen.getByLabelText('Time zone'), '+1')
  await userEvent.click(screen.getByRole('link', { name: 'Second tab' }))
  expect(router.state.location.search).toBe('?tab=2')
  await userEvent.click(screen.getByRole('link', { name: 'Sign in again' }))
  expect(await screen.findByTestId('where')).toHaveTextContent('/login')
  unmount()
  renderInDataRouter(<Page save={async () => {}} />)
  await userEvent.click(screen.getByRole('link', { name: 'Other page' }))
  expect(await screen.findByTestId('where')).toHaveTextContent('/other')
})

test('closing the tab asks only while there are edits', async () => {
  renderInDataRouter(<Page save={async () => {}} />)
  const leave = () => { const e = new Event('beforeunload', { cancelable: true }); window.dispatchEvent(e); return e.defaultPrevented }
  expect(leave()).toBe(false)
  await userEvent.type(screen.getByLabelText('Time zone'), '+1')
  expect(leave()).toBe(true)
})

test('a refused field without an id is found in its closed part too', async () => {
  function Plain() {
    const [saved] = useState({ port: '80' })
    const form = useSettingsForm({ saved, sections: [{ id: 'b', label: 'Basics', keys: ['port'], save: async () => {} }] })
    return (
      <SettingsForm form={form}>
        <details open><summary>More</summary><input aria-label="Port" required value={form.values.port} onChange={(e) => form.set('port', e.target.value)} /></details>
      </SettingsForm>
    )
  }
  renderInDataRouter(<Plain />)
  await userEvent.clear(screen.getByLabelText('Port'))
  const part = screen.getByText('More').closest('details')!
  part.open = false
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(part.open).toBe(true)
  expect(screen.getByLabelText('Port')).toHaveFocus()
})
