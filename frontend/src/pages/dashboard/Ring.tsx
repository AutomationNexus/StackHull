/* One host figure as a dial. The dial is a `meter` that says its name and figure; the words beside it are plain text. */
import type { ReactNode } from 'react'
import { pct } from './format'

/** The circle's length for r = 45, in hundredths. */
const PER_CENT = 2.827

export function Ring({ label, title, value, tone, children }: {
  /** The meter's name, e.g. "CPU use". */
  label: string
  title: ReactNode
  value: number | null | undefined
  tone?: 'warn' | 'fail'
  children?: ReactNode
}) {
  const shown = Math.min(100, Math.max(0, value ?? 0))
  return (
    <li className="dash-ring">
      <span className="dash-dial" role="meter" aria-label={label} data-tone={tone}
        aria-valuenow={value ?? 0} aria-valuemin={0} aria-valuemax={100} aria-valuetext={pct(value)}>
        <svg viewBox="0 0 104 104" aria-hidden="true" focusable="false">
          <circle cx="52" cy="52" r="45" />
          {shown > 0 && <circle className="dash-dial-fill" cx="52" cy="52" r="45" strokeDasharray={`${(shown * PER_CENT).toFixed(1)} 283`} />}
        </svg>
        <strong>{pct(value)}</strong>
      </span>
      <span className="dash-ring-text"><b>{title}</b>{children}</span>
    </li>
  )
}
