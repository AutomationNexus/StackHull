import { useId } from 'react'
import type { Schemas } from '../../../api/client'
import { Field } from './Field'
import type { Errors } from './model'

const MODES = ['none', 'dri', 'nvidia']

/** GPU mode; a mode the host can't serve is disabled with the check's fix hint under it. */
export function GpuField({ value, modes, errors, onChange }: {
  value: string
  modes: Record<string, Schemas['GpuModeOut']> | null | undefined
  errors: Errors
  onChange: (v: string) => void
}) {
  const id = useId()
  const refused = MODES.filter((m) => modes?.[m]?.available === false)
  const invalid = (errors.gpu ?? []).length > 0
  return (
    <div className="gpu-field">
      <Field label="GPU" errors={errors} at="gpu" id={id}>
        {/* a native select: the Select primitive has no per-option `disabled` */}
        <select id={id} value={value} aria-invalid={invalid || undefined} aria-describedby={invalid ? `${id}-error` : undefined}
          onChange={(e) => onChange(e.target.value)}>
          {MODES.map((m) => <option key={m} value={m} disabled={refused.includes(m)}>{m}</option>)}
        </select>
      </Field>
      {refused.map((m) => <p key={m} className="field-help">{`${m}: ${modes?.[m]?.hint ?? 'not available on this host'}`}</p>)}
    </div>
  )
}
