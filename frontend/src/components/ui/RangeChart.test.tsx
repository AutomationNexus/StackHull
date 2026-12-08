import { render, screen } from '@testing-library/react'
import { expect, test } from 'vitest'
import { RangeChart } from './RangeChart'

const fmt = (v: number) => `${v.toFixed(1)}%`
const at = (m: number) => 1_700_000_000 + m * 60

test('draws one line for one contiguous run and summaries the figures', () => {
  const { container } = render(
    <RangeChart points={[{ at: at(0), value: 10 }, { at: at(1), value: 40 }, { at: at(2), value: 25 }]}
      label="CPU use" format={fmt} timeLabel={(t) => `${t}`} />,
  )
  const svg = screen.getByRole('img', { name: /CPU use: 3 samples from 10\.0% to 40\.0%, latest 25\.0%\./ })
  expect(svg.querySelectorAll('polyline.chart-line')).toHaveLength(1)
  expect(svg.querySelectorAll('polygon.chart-area')).toHaveLength(1)
  expect(container.querySelectorAll('.chart-grid')).toHaveLength(3)
})

test('breaks the line at a null bucket and keeps short runs as separate segments', () => {
  render(
    <RangeChart
      points={[
        { at: at(0), value: 10 }, { at: at(1), value: 20 }, { at: at(2), value: null },
        { at: at(3), value: 30 }, { at: at(4), value: 50 },
      ]}
      label="CPU use" format={fmt} timeLabel={(t) => `${t}`}
    />,
  )
  expect(screen.getByRole('img').querySelectorAll('polyline.chart-line')).toHaveLength(2)
})

test('a single sample is a dot, and the axis shows the first and last bucket', () => {
  const { container } = render(
    <RangeChart points={[{ at: at(0), value: 5 }]} label="CPU use" format={fmt} timeLabel={(t) => `t${t - at(0)}`} />,
  )
  expect(screen.getByRole('img', { name: /1 sample/ })).toBeInTheDocument()
  expect(container.querySelectorAll('circle.chart-dot')).toHaveLength(1)
  expect(screen.getAllByText('t0')).toHaveLength(2) // one bucket: the axis names it on both ends
})

test('a series with no readings says so instead of drawing an empty frame', () => {
  render(<RangeChart points={[{ at: at(0), value: null }]} label="CPU use" format={fmt} timeLabel={(t) => `${t}`} />)
  expect(screen.getByText('No samples in this range.')).toBeInTheDocument()
  expect(screen.queryByRole('img')).not.toBeInTheDocument()
})

test('values above the scale are clamped, not drawn outside the frame', () => {
  const { container } = render(
    <RangeChart points={[{ at: at(0), value: 0 }, { at: at(1), value: 250 }]} label="CPU use" format={fmt} timeLabel={(t) => `${t}`} />,
  )
  const points = container.querySelector('polyline.chart-line')?.getAttribute('points') ?? ''
  const y = Number(points.split(' ').at(-1)?.split(',')[1])
  expect(y).toBe(8) // the top padding row for max=100
})
