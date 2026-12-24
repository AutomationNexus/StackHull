import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, test, vi } from 'vitest'
import { ReportList, type ReportRow } from './ReportList'

const row = (id: string, o: Partial<ReportRow> = {}): ReportRow => ({
  id, generated_at: '2026-12-24T10:00:00Z', v1_version: '1.9.0', blocker_count: 0, source: 'job', can_apply: true, refused_reason: null, ...o,
})
const ROWS = [row('a'), row('b', { source: 'cli', v1_version: null }), row('c', { blocker_count: 1, can_apply: false, refused_reason: 'it has blockers' }), row('d', { can_apply: false })]

test('one report is chosen; those Apply would refuse are off and say why', async () => {
  const onPick = vi.fn()
  render(<ReportList rows={ROWS} value="a" disabled={false} onPick={onPick} />)
  const radios = screen.getAllByRole('radio')
  expect(radios.map((r) => (r as HTMLInputElement).disabled)).toEqual([false, false, true, true])
  expect(radios[0]).toBeChecked()
  expect(radios[0]).toHaveAccessibleName('2026-12-24 10:00 UTC v1 1.9.0, no blockers, made in the panel')
  expect(radios[2]).toHaveAccessibleName(/1 blocker, made in the panel/)
  expect(radios[2]).toHaveAccessibleDescription("Can't be applied: it has blockers")
  expect(radios[3]).toHaveAccessibleDescription("Can't be applied: the server gave no reason")
  await userEvent.click(radios[1])
  expect(onPick).toHaveBeenCalledWith('b')
})

test('all off while something runs', () => {
  render(<ReportList rows={ROWS} value={null} disabled onPick={() => undefined} />)
  for (const r of screen.getAllByRole('radio')) expect(r).toBeDisabled()
  expect(screen.getByRole('group', { name: 'Report to apply' })).toBeDisabled()
})
