import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, test, vi } from 'vitest'
import { res, sent, stubFetch } from '../../test/helpers'
import { renderAt } from '../../test/render'
import { AgentDialog } from './AgentDialog'

afterEach(() => vi.unstubAllGlobals())

const open = () => {
  const calls = { onSaved: vi.fn(), onCancel: vi.fn() }
  renderAt(<AgentDialog rows={[]} receiverReady {...calls} />, '/')
  return calls
}

test('a refused agent keeps the dialog open with the reason, and nothing is reported as saved', async () => {
  stubFetch({ 'POST /api/observe/agents': res({ code: 'conflict', message: 'too many agents' }, 409) })
  const { onSaved } = open()
  await userEvent.type(screen.getByLabelText('Agent id'), 'pve-a')
  await userEvent.type(screen.getByLabelText('Name'), 'Node A')
  await userEvent.click(screen.getByRole('button', { name: 'Add agent' }))
  expect(await screen.findByText(/too many agents/)).toBeInTheDocument()
  expect(screen.getByLabelText('Name')).toHaveValue('Node A')
  expect(onSaved).not.toHaveBeenCalled()
})

test('a saved agent is reported by name, and Cancel sends nothing', async () => {
  const f = stubFetch({ 'POST /api/observe/agents': res({}, 201) })
  const { onSaved, onCancel } = open()
  await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
  expect(onCancel).toHaveBeenCalled()
  expect(sent(f, 'POST /api/observe/agents')).toBeUndefined()
  await userEvent.type(screen.getByLabelText('Agent id'), 'pve-a')
  await userEvent.type(screen.getByLabelText('Name'), 'Node A')
  await userEvent.click(screen.getByRole('button', { name: 'Add agent' }))
  await waitFor(() => expect(onSaved).toHaveBeenCalledWith('Added Node A.'))
})
