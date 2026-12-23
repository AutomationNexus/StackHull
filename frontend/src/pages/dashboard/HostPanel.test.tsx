/* host figures from the page's poller and the system facts from the shell's one poller: a readable
   host is tiles and meters, an unreadable one is a status line (never a row of zeroes), and a failed poll keeps
   the last figures beside its alert. */
import { act, render as mount, screen, within } from '@testing-library/react'
import type { ReactElement } from 'react'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, test, vi } from 'vitest'
import type { Schemas } from '../../api/client'
import type { HostStatsState } from '../../hooks/useHostStats'
import type { SystemInfoState } from '../../hooks/useSystemInfo'
import { res, stubFetch } from '../../test/helpers'
import { HostPanel } from './HostPanel'
import type { Query } from './query'

const stats = (over: Partial<HostStatsState> = {}): HostStatsState => ({
  history: { cpu: [1], memory: [2], disks: { root: [3] } }, ...over,
})
const host = {
  available: true, cpu_percent: 12.34, cpu_count: 8,
  memory: { percent: 50, used: 1024, total: 2048 },
  disks: [{ name: 'root', percent: 91, used: 1024, total: 2048, path: '/' }],
}
const info = (data?: unknown, error?: string) => ({ data, error } as unknown as SystemInfoState)
const q = <T,>(data?: T, error?: string): Query<T> => ({ data, error, reload: () => undefined })
const reads = {
  updates: q([{ app: 'a' }, { app: 'a' }, { app: 'b' }] as unknown as Schemas['UpdateOut'][]),
  certs: q([{ name: 'example.com', status: 'active', days_left: 5, last_error: null }] as unknown as Schemas['CertOut'][]),
}
const read = () => stats({ data: { age_seconds: 1, host } as unknown as Schemas['SystemStats'] })
const render = (ui: ReactElement) => mount(ui, { wrapper: MemoryRouter })
afterEach(() => vi.unstubAllGlobals())

test('a readable host is tiles, meters and the four facts an operator quotes', () => {
  render(<HostPanel {...reads}
    stats={stats({ data: { age_seconds: 12, host } as unknown as Schemas['SystemStats'] })}
    info={info({
      version: '1.2.3', state_dir: '/var/lib/hull',
      network: { exists: false, name: 'hullnet' },
      listeners: { loopback: '127.0.0.1:80', bridge: '172.30.0.1:80', bridge_up: false },
      jobs_running: 2, jobs_interrupted: 1,
    })} />)
  const panel = screen.getByRole('region', { name: 'Host' })
  expect(panel).toHaveTextContent('12 s ago')
  expect(screen.getByText('12.3%')).toBeInTheDocument()
  expect(screen.getByText('8 cores')).toBeInTheDocument()
  expect(screen.getByText('50.0%')).toBeInTheDocument()
  expect(screen.getAllByText('1.0 KiB of 2.0 KiB')).toHaveLength(2) // memory and the disk
  expect(screen.getByText('91.0%')).toBeInTheDocument()
  expect(screen.getByText('/')).toBeInTheDocument()
  expect(screen.getByRole('meter', { name: 'CPU use' })).toHaveAttribute('aria-valuenow', '12.34')
  expect(screen.getByRole('meter', { name: 'Disk root' })).toHaveAttribute('data-tone', 'fail')
  const facts = screen.getByLabelText('System facts')
  expect(within(facts).getByText('1.2.3')).toBeInTheDocument()
  expect(within(facts).getByText('/var/lib/hull')).toBeInTheDocument()
  expect(within(facts).getByText('hullnet (missing)')).toBeInTheDocument()
  expect(within(facts).getByText('127.0.0.1:80, 172.30.0.1:80 (down)')).toBeInTheDocument()
  expect(within(facts).getByRole('link', { name: '2 running, 1 interrupted' })).toHaveAttribute('href', '/jobs')
  expect(within(facts).getByText('2 apps checked')).toBeInTheDocument()
  expect(facts).toHaveTextContent('example.com')
  expect(within(facts).getByText('active')).toHaveAttribute('data-tone', 'fail') // five days left
  expect(screen.getByRole('link', { name: 'Open stats' })).toHaveAttribute('href', '/system/stats')
})

test('a failed update or certificate read is not a figure', () => {
  render(<HostPanel stats={read()} info={info()} updates={q<Schemas['UpdateOut'][]>(undefined, 'down')} certs={q<Schemas['CertOut'][]>(undefined, 'down')} />)
  expect(within(screen.getByLabelText('System facts')).getByText('check unavailable')).toBeInTheDocument()
})

test('the lines of the last minutes are drawn once there is more than one sample', () => {
  const history = { cpu: [1, 2], memory: [2, 3], disks: { root: [3, 4] } }
  const { container } = render(<HostPanel {...reads} stats={stats({ history, data: { age_seconds: 1, host } as unknown as Schemas['SystemStats'] })} info={info()} />)
  expect(container.querySelectorAll('.dash-trends .spark')).toHaveLength(3)
  expect(container.querySelector('.dash-trends')).toHaveTextContent('CPUMemoryDisk root')
})

test('opening "About this host" reads the port forwards, and lists the proven ones too', async () => {
  const f = stubFetch({ 'GET /api/system/forwards': res({ forwards: [{
    id: 'app:443/tcp', app: 'app', port: 443, proto: 'tcp', need: 'required', probe: 'tls', families: ['v4'], verifiable: true,
    state: 'done', open: false,
  }] }) })
  const { container } = render(<HostPanel {...reads} stats={read()} info={info()} />)
  expect(f).not.toHaveBeenCalled()
  const about = container.querySelector('details')!
  await act(async () => {
    about.open = true
    about.dispatchEvent(new Event('toggle'))
  })
  const all = within(await screen.findByRole('group', { name: 'All port forwards' }))
  expect(all.getByText(/app 443\/tcp: ticked off by hand/)).toBeInTheDocument()
  expect(all.getByRole('button', { name: 'Untick app 443/tcp' })).toBeInTheDocument()
})

test('an unreadable host is a status line, not zeroes', () => {
  render(<HostPanel {...reads}
    stats={stats({ data: { age_seconds: null, host: { available: false } } as unknown as Schemas['SystemStats'] })}
    info={info(undefined, 'info down')} />)
  expect(screen.getByRole('status')).toHaveTextContent('this manager is not running on Linux, or /proc cannot be read')
  expect(screen.queryByText('8 cores')).toBeNull()
  expect(within(screen.getByLabelText('System facts')).getByText('info down')).toBeInTheDocument()
})

test('a failed poll keeps the panel as a busy shell on the first try and an alert after one', () => {
  const { rerender } = render(<HostPanel {...reads} stats={stats()} info={info()} />)
  expect(screen.getByRole('region', { name: 'Host' })).toHaveAttribute('aria-busy', 'true')
  rerender(<HostPanel {...reads} stats={stats({ error: 'stats down' })} info={info()} />)
  expect(screen.getByRole('alert')).toHaveTextContent('stats down')
  expect(screen.getByRole('region', { name: 'Host' })).not.toHaveAttribute('aria-busy')
})

test('a missing network or a listener that is down is said outside the closed part; a good host says nothing', () => {
  const system = (exists: boolean, bridge: string | null, bridge_up: boolean) => info({
    version: '1', state_dir: '/s', network: { exists, name: 'hullnet' }, listeners: { loopback: '127.0.0.1:80', bridge, bridge_up },
    jobs_running: 0, jobs_interrupted: 0,
  })
  const { rerender } = render(<HostPanel {...reads} stats={read()} info={system(false, '172.30.0.1:80', false)} />)
  const [network, bridge] = screen.getAllByRole('status')
  expect(network).toHaveTextContent('The StackHull network hullnet is missing.')
  expect(bridge).toHaveTextContent('StackHull does not answer on 172.30.0.1:80')
  for (const line of [network, bridge]) {
    expect(line).toHaveAttribute('data-tone', 'warn')
    expect(line.closest('details')).toBeNull()
  }
  rerender(<HostPanel {...reads} stats={read()} info={system(true, '172.30.0.1:80', true)} />)
  expect(screen.queryByRole('status')).toBeNull()
  rerender(<HostPanel {...reads} stats={read()} info={system(true, null, false)} />) // no bridge address is set yet
  expect(screen.queryByRole('status')).toBeNull()
})
