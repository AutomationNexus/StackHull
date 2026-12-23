/* ColoursDialog: light or dark, the palette and calm motion. Every choice applies at once and is remembered in this
   browser only, so each person keeps their own; there is nothing to save. */
import { useId } from 'react'
import { PALETTES } from '../../lib/palettes'
import { Button } from '../ui/Button'
import { Toggle } from '../ui/Field'
import { useModal } from '../useModal'
import type { ThemeMode } from './storage'
import type { ThemeControl } from './useTheme'

const MODES: readonly { mode: ThemeMode; label: string }[] = [
  { mode: 'device', label: 'Match device' },
  { mode: 'dark', label: 'Dark' },
  { mode: 'light', label: 'Light' },
]

export function ColoursDialog({ look, onClose }: { look: ThemeControl; onClose: () => void }) {
  const ref = useModal()
  const id = useId()
  return (
    <dialog ref={ref} className="wide" aria-labelledby={`${id}-title`} aria-describedby={`${id}-lead`}
      onCancel={(e) => { e.preventDefault(); onClose() }}
      onKeyDown={(e) => { if (e.key === 'Escape') { e.preventDefault(); onClose() } }}>
      <h2 id={`${id}-title`}>Colours</h2>
      <p id={`${id}-lead`}>Each person can pick their own. It changes at once, in this browser only.</p>
      <div className="seg" role="group" aria-label="Light or dark">
        {MODES.map((m) => (
          <button key={m.mode} type="button" aria-pressed={look.mode === m.mode} onClick={() => look.setMode(m.mode)}>{m.label}</button>
        ))}
      </div>
      <div className="pals" role="group" aria-label="Palette">
        {PALETTES.map((p) => (
          <button key={p.id} type="button" aria-pressed={look.palette === p.id} onClick={() => look.setPalette(p.id)}>
            <i data-theme={look.theme} data-pal={p.id} aria-hidden="true" />
            <b>{p.name}</b>{' '}
            <small>{p.hint}</small>
          </button>
        ))}
      </div>
      <Toggle label="Calm motion" checked={look.calm} aria-describedby={`${id}-calm`} onChange={(e) => look.setCalm(e.target.checked)} />
      <p id={`${id}-calm`} className="muted">Switches off the movement that is only there for looks.</p>
      <div className="actions"><Button variant="primary" onClick={onClose}>Done</Button></div>
    </dialog>
  )
}
