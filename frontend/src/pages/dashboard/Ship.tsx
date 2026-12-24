/* The hero's ship: one container per installed app, from `shipLayout`. The whole drawing is decoration and hidden from
   assistive technology: the hero's sentence says the same in words, and the app list below is the real list. Icons go
   through `<image href>`, never inlined, so an SVG file cannot run script. Colours and motion are in dashboard.css. */
import { useState } from 'react'
import type { Tile } from './appLink'
import { shipLayout, type Box } from './shipLayout'

/** Two swells of the same length, so moving a strip by one swell (480 units) loops without a seam. */
const wave = (y: number, h: number) =>
  `M0 ${y}${Array.from({ length: 24 }, (_, i) => `q30 ${i % 2 ? h : -h} 60 0t60 0`).join('')}V70H0Z`
const NAME_MAX = 16

function Logo({ app }: { app: Tile }) {
  const [failed, setFailed] = useState(false)
  if (app.has_icon && !failed) {
    return <image href={`/api/apps/${app.id}/icon`} x="30" y="10.5" width="32" height="32" onError={() => setFailed(true)} />
  }
  return <text className="dash-box-letter" x="46" y="34.5" textAnchor="middle">{(app.name || app.id).charAt(0).toUpperCase()}</text>
}

function Container({ box }: { box: Box }) {
  const { app } = box
  const body = (
    <>
      <rect className="dash-box-side" width="92" height="53" rx="5" />
      <path className="dash-box-ribs" d="M9 8v37M17 8v37M75 8v37M83 8v37" />
      {app
        ? <><rect className="dash-box-plate" x="25" y="5.5" width="42" height="42" rx="10" /><Logo app={app} /></>
        : <text className="dash-box-more" x="46" y="35" textAnchor="middle">{`+${box.more}`}</text>}
    </>
  )
  return (
    <g className="dash-box" data-state={box.state} data-paint={box.paint} data-hangs={box.hangs || undefined}
      transform={`translate(${box.x.toFixed(1)} ${box.y.toFixed(1)}) scale(${box.scale.toFixed(3)})`}>
      {box.hangs
        ? <g transform="translate(0 -30)"><g className="dash-hang"><path className="dash-rope" d="M46 -62V-24L8 0M46 -24L84 0" />{body}</g></g>
        : body}
    </g>
  )
}

export function Ship({ apps, name }: { apps: readonly Tile[]; name: string | null }) {
  const label = (name || 'StackHull').toUpperCase()
  return (
    <svg className="dash-ship" viewBox="0 -34 600 374" aria-hidden="true" focusable="false">
      <defs>
        <linearGradient id="dash-hull" x1="0" y1="0" x2="1" y2="0">
          <stop className="dash-hull-a" offset="0" /><stop className="dash-hull-b" offset="1" />
        </linearGradient>
      </defs>
      <path className="dash-bridge" d="M40 238V112h20V78h38v34h20v126z" />
      <path className="dash-bridge-glass" d="M50 126h58v15H50z" />
      <path className="dash-bridge-windows" d="M52 160h12m10 0h12m10 0h10M52 182h12m10 0h12m10 0h10M52 204h12m10 0h12m10 0h10" />
      <path className="dash-funnel" d="M66 78h26v13H66z" />
      <path className="dash-mast" d="M79 78V48" />
      {shipLayout(apps).map((box) => <Container key={box.app?.id ?? 'more'} box={box} />)}
      <path fill="url(#dash-hull)" d="M14 238H500C540 238 566 228 594 212L552 322Q546 336 530 336H60Q42 336 36 320Z" />
      <path className="dash-hull-line" d="M25 268H574" />
      <text className="dash-hull-name" x="58" y="300">{label.length > NAME_MAX ? `${label.slice(0, NAME_MAX - 1)}…` : label}</text>
    </svg>
  )
}

/** The water in front of the hull. */
export function Sea() {
  return (
    <div className="dash-sea" aria-hidden="true">
      <svg viewBox="0 0 2880 70" focusable="false"><path className="dash-wave-back" d={wave(26, 16)} /></svg>
      <svg viewBox="0 0 2880 70" focusable="false"><path className="dash-wave-front" d={wave(42, 12)} /></svg>
    </div>
  )
}
