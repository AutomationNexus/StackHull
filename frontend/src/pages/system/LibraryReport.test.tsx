import { act, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type { Schemas } from '../../api/client'
import { FakeEventSource, res, sent, sentCount, stubEventSource, stubFetch } from '../../test/helpers'
import { LibraryReport } from './LibraryReport'

type Report = Schemas['LibraryReport']
type Count = Schemas['ReportGroup']

beforeEach(() => {
  document.cookie = 'hull_csrf=tok'
  stubEventSource()
})
afterEach(() => vi.unstubAllGlobals())

const URL = '/api/system/library-report'
const items = (kind: string, group: string, offset = 0) => `GET ${URL}/items?kind=${kind}&group=${group}&offset=${String(offset)}&limit=50`
const side = (app: 'mycelium' | 'radarr' | 'sonarr', name: string, more: Partial<Schemas['ReportSide']> = {}): Schemas['ReportSide'] => ({
  app, name, state: 'ok', why: null, titles: 4, unmatched: 0, unchecked: 0, ...more,
})
const IDS = ['local_only', 'stream_only', 'neither', 'failed', 'unopened'] as const
const groups = (known: Partial<Record<string, Partial<Count>>> = {}): Count[] =>
  (['films', 'series'] as const).flatMap((kind) =>
    IDS.map((group) => ({ kind, group, titles: 0, rows: 0, episodes: 0, ...known[`${kind} ${group}`] })))
const report = (more: Partial<Report> = {}): Report => ({
  at: new Date(Date.now() - 2 * 3_600_000).toISOString(), problem: null, not_on_share: 0, upcoming: { films: 0, series: 0 },
  sides: [side('mycelium', 'Mycelium'), side('radarr', 'Radarr'), side('sonarr', 'Sonarr')], groups: groups(), ...more,
})
const film = (n: number): Schemas['ReportItem'] => ({ title: `Film ${String(n)}`, year: 2001, season: null, episodes: null, of: null })
const page = (list: Schemas['ReportItem'][], total = list.length): Schemas['ReportPage'] => ({ at: 'x', total, items: list })

test('without a report it says so; a start posts once, blocks the button and shows the job', async () => {
  const f = stubFetch({ [`GET ${URL}`]: res(report({ at: null, sides: [], groups: [] })), [`POST ${URL}`]: res({ job_id: 7 }, 202) })
  render(<LibraryReport />)
  expect(await screen.findByRole('heading', { name: 'No report yet' })).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Make a new report' }))
  expect(await screen.findByRole('region', { name: 'Job 7' })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Make a new report' })).toBeDisabled()
  expect(sent(f, `POST ${URL}`)).toBeDefined()
  act(() => FakeEventSource.instances[0].emit({ type: 'status', status: 'succeeded' }))
  await vi.waitFor(() => expect(sentCount(f, `GET ${URL}`)).toBe(2)) // the new report is fetched
  expect(screen.getByRole('button', { name: 'Make a new report' })).toBeEnabled()
})

test('a start that is refused shows why and can be tried again', async () => {
  stubFetch({ [`GET ${URL}`]: res(report()), [`POST ${URL}`]: res({ code: 'job_conflict', message: 'it runs already' }, 409) })
  render(<LibraryReport />)
  await userEvent.click(await screen.findByRole('button', { name: 'Make a new report' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('it runs already')
  expect(screen.getByRole('button', { name: 'Make a new report' })).toBeEnabled()
})

test('it says how old the report is, and what is only counted', async () => {
  stubFetch({
    [`GET ${URL}`]: res(report({
      not_on_share: 1, upcoming: { films: 12, series: null }, sides: [side('mycelium', 'Mycelium', { unmatched: 3 }), side('radarr', 'Radarr'), side('sonarr', 'Sonarr')],
    })),
  })
  render(<LibraryReport />)
  const both = within((await screen.findAllByRole('region', { name: 'Both sides' }))[0])
  expect(both.getByText(/^2 h/)).toBeInTheDocument()
  expect(both.getByRole('row', { name: /Mycelium Complete 4 3/ })).toBeInTheDocument()
  expect(both.getByText(/no usable IMDb id/)).toBeInTheDocument()
  expect(screen.getByText(/^1 title or episode in Mycelium's list/)).toBeInTheDocument()
  expect(screen.getByText(/films 12, episodes not known\./)).toBeInTheDocument()
  expect(screen.getByRole('heading', { name: 'None' })).toBeInTheDocument()
})

test('a side that is away reads Not known, never 0, and its list is not asked for', async () => {
  const away = { titles: null, rows: null, episodes: null }
  const f = stubFetch({
    [`GET ${URL}`]: res(report({
      sides: [side('mycelium', 'Mycelium'), side('radarr', 'Radarr', { state: 'stopped', why: 'it is stopped', titles: null }), side('sonarr', 'Sonarr')],
      groups: groups({ 'films local_only': away, 'films stream_only': away, 'films neither': away }),
    })),
  })
  render(<LibraryReport />)
  expect(await screen.findByRole('row', { name: /Radarr Stopped Not known 0 it is stopped/ })).toBeInTheDocument()
  expect(screen.getByRole('row', { name: 'Local file, no streamed copy Not known 0' })).toBeInTheDocument()
  expect(screen.getByRole('heading', { name: 'Not known' })).toBeInTheDocument()
  expect(f.mock.calls.some(([path]) => path.includes('/items'))).toBe(false)
})

test('a list comes page by page, and a cut list says so', async () => {
  const first = Array.from({ length: 50 }, (_, n) => film(n))
  const f = stubFetch({
    [`GET ${URL}`]: res(report({ groups: groups({ 'films local_only': { titles: 90, rows: 90 } }) })),
    [items('films', 'local_only')]: res(page(first, 60)),
    [items('films', 'local_only', 50)]: res(page([film(50)], 60)),
  })
  render(<LibraryReport />)
  expect(await screen.findByText('Film 49')).toBeInTheDocument()
  expect(screen.getByText('1 to 50 of 60')).toBeInTheDocument()
  expect(screen.getByText('Only the first 60 of 90 rows are kept in the report.')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Previous' })).toBeDisabled()
  await userEvent.click(screen.getByRole('button', { name: 'Next' }))
  expect(await screen.findByText('Film 50')).toBeInTheDocument()
  expect(screen.getByText('51 to 60 of 60')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Next' })).toBeDisabled()
  await userEvent.click(screen.getByRole('button', { name: 'Previous' }))
  expect(await screen.findByText('Film 0')).toBeInTheDocument()
  expect(sentCount(f, items('films', 'local_only', 50))).toBe(1)
})

test('series are listed per season; did not play and never opened are separate choices', async () => {
  stubFetch({
    [`GET ${URL}`]: res(report({
      groups: groups({ 'series local_only': { titles: 1, rows: 2, episodes: 4 }, 'series failed': { titles: 1, rows: 1, episodes: 1 } }),
    })),
    [items('series', 'local_only')]: res(page([
      { title: 'Show', year: 2004, season: 0, episodes: 1, of: 1 }, { title: 'Show', year: 2004, season: 2, episodes: 3, of: 8 },
    ])),
    [items('series', 'failed')]: res(page([{ title: 'Broken off', year: null, season: 1, episodes: 1, of: 9 }])),
  })
  render(<LibraryReport />)
  await userEvent.click(await screen.findByRole('button', { name: 'Series' }))
  expect(await screen.findByRole('row', { name: 'Show 2004 2 3 of 8' })).toBeInTheDocument()
  expect(screen.getByRole('row', { name: 'Show 2004 Specials 1 of 1' })).toBeInTheDocument()
  expect(screen.getByRole('row', { name: 'Local file, no streamed copy 0 1 (4 episodes)' })).toBeInTheDocument()
  const pick = screen.getByRole('combobox', { name: 'Show' })
  await userEvent.selectOptions(pick, 'Streamed copy that did not play the last time')
  expect(await screen.findByRole('row', { name: 'Broken off 1 1 of 9' })).toBeInTheDocument()
  await userEvent.selectOptions(pick, 'Streamed copy, never opened as far as Mycelium knows')
  expect(screen.getByRole('heading', { name: 'None' })).toBeInTheDocument()
})

test('a damaged report and a failed list say so', async () => {
  stubFetch({ [`GET ${URL}`]: res(report({ at: null, sides: [], groups: [], problem: 'the last report cannot be read; make a new one' })) })
  const { unmount } = render(<LibraryReport />)
  expect(await screen.findByText(/make a new one/)).toBeInTheDocument()
  expect(screen.queryByRole('heading', { name: 'No report yet' })).not.toBeInTheDocument()
  unmount()
  stubFetch({ [`GET ${URL}`]: res(report({ groups: groups({ 'films local_only': { titles: 1, rows: 1 } }) })) })
  render(<LibraryReport />)
  expect(await screen.findByRole('alert')).toHaveTextContent('nope')
})
