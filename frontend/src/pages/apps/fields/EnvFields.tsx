import { Button } from '../../../components/ui/Button'
import { Input, Select, Toggle } from '../../../components/ui/Field'
import { SettingRow } from '../../../components/ui/SettingRow'
import { Field } from './Field'
import type { Draft, Errors, Extra, Spec } from './model'

function SettingField({ spec, value, error, changed, onChange }: {
  spec: Spec; value: string | boolean | null; error?: string; changed: boolean; onChange: (v: string | boolean | null) => void
}) {
  const hint = spec.default === null || spec.default === undefined ? 'no default (not set)' : `default: ${String(spec.default)}`
  const text = typeof value === 'string' ? value : ''
  const typed = (v: string) => onChange(v === '' ? null : v) // an empty field is "not set", the same as the default
  return (
    <SettingRow label={spec.label} help={spec.help ? (spec.type === 'bool' ? spec.help : `${spec.help} (${hint})`) : hint}
      error={error} changed={changed} isDefault={value === null} onReset={() => onChange(null)}>
      {spec.type === 'bool'
        ? <Toggle checked={value === null ? spec.default === true : value === true} onChange={(e) => onChange(e.target.checked)} />
        : spec.type === 'enum'
          ? <Select value={text} onChange={(e) => typed(e.target.value)}
              options={[{ value: '', label: `(default${spec.default ? `: ${String(spec.default)}` : ''})` }, ...(spec.choices ?? []).map((c) => ({ value: c, label: c }))]} />
          : <Input type={spec.type === 'int' ? 'number' : 'text'} value={text} min={spec.min ?? undefined} max={spec.max ?? undefined}
              maxLength={spec.type === 'string' ? spec.max_length : undefined} onChange={(e) => typed(e.target.value)} />}
    </SettingRow>
  )
}

/** The manifest's editable settings, generated from its schema; a value of null is the default. */
export function SettingsFields({ specs, draft, errors, changed = () => false, onChange }: {
  specs: Spec[]; draft: Draft; errors: Errors; changed?: (key: string) => boolean; onChange: (key: string, v: string | boolean | null) => void
}) {
  return specs.map((s) => (
    <SettingField key={s.key} spec={s} value={draft[s.key] ?? null} error={errors[`settings.${s.key}`]?.join(' ')}
      changed={changed(s.key)} onChange={(v) => onChange(s.key, v)} />
  ))
}

/** Free-form extra variables: a secret's value is write-only (shown as dots, replaced by typing a new one). */
export function ExtraEnvFields({ rows, errors, onChange }: { rows: Extra[]; errors: Errors; onChange: (rows: Extra[]) => void }) {
  const set = (i: number, patch: Partial<Extra>) => onChange(rows.map((r, j) => (j === i ? { ...r, ...patch } : r)))
  return (
    <div className="env-extra">
      <h3 className="sub-head">Extra environment variables</h3>
      {(errors.extra_env ?? []).map((m) => <p key={m} role="alert" className="field-error">{m}</p>)}
      {rows.map((r, i) => (
        <div className="row" key={i}>
          <Field label="Name" errors={errors} at={`extra_env.${i}.name`}>
            <Input value={r.name} onChange={(e) => set(i, { name: e.target.value })} />
          </Field>
          <Field label="Value" errors={errors} at={`extra_env.${i}.value`}>
            <Input type={r.secret ? 'password' : 'text'} autoComplete={r.secret ? 'new-password' : undefined} value={r.value ?? ''} placeholder={r.value === undefined ? '•••' : undefined}
              onChange={(e) => set(i, { value: e.target.value })} />
          </Field>
          <Toggle label="Secret" checked={r.secret} onChange={(e) => set(i, { secret: e.target.checked, value: e.target.checked ? r.value : r.value ?? '' })} />
          <Button size="sm" variant="ghost" type="button" onClick={() => onChange(rows.filter((_, j) => j !== i))}>{`Remove ${r.name || 'variable'}`}</Button>
        </div>
      ))}
      <Button size="sm" type="button" onClick={() => onChange([...rows, { name: '', secret: false, value: '' }])}>Add variable</Button>
    </div>
  )
}
