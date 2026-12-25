import { Button } from '../../../components/ui/Button'
import { Input, Select, Toggle } from '../../../components/ui/Field'
import { SettingRow } from '../../../components/ui/SettingRow'
import { Field } from './Field'
import type { DeclaredSecret, Draft, Errors, Extra, Spec } from './model'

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

function secretState(s: DeclaredSecret, row: Extra | undefined): string {
  if (!row) return s.set ? 'The stored value is removed when you save.' : 'Not set.'
  if (row.value !== undefined) return s.set ? 'The stored value is replaced when you save.' : 'Not set. The value is stored when you save.'
  return s.plain_text
    ? 'Set, but still stored as plain text. A new value is safer. Saving another change under Options, VPN or Advanced moves the value it has to the secret store, but one with a single quote or a backslash at the end stays until you enter a new one.'
    : 'Set. Type a new value to replace it.'
}

/**
 * The secrets a pack declares: a write-only field each, so a stored value is only ever "set". Their rows stay in the
 * one list a save sends (`saved` is the stored one, for the place of a row that is kept after all).
 */
export function DeclaredSecrets({ secrets, rows, saved, errors, onChange }: {
  secrets: DeclaredSecret[]; rows: Extra[]; saved: Extra[]; errors: Errors; onChange: (rows: Extra[]) => void
}) {
  const at = (s: DeclaredSecret) => rows.findIndex((r) => r.declared && r.name === s.env)
  const drop = (i: number) => onChange(rows.filter((_, j) => j !== i))
  const put = (s: DeclaredSecret, i: number, value?: string) => {
    const row: Extra = { name: s.env, secret: true, declared: true, ...(value !== undefined && { value }) }
    if (i >= 0) return onChange(rows.map((r, j) => (j === i ? row : r)))
    const was = saved.findIndex((r) => r.declared && r.name === s.env)
    onChange(was < 0 ? [...rows, row] : [...rows.slice(0, was), row, ...rows.slice(was)])
  }
  const type = (s: DeclaredSecret, i: number, text: string) => {
    if (text !== '') put(s, i, text)
    else if (s.set) put(s, i) // an emptied field keeps the stored value: only Remove takes it away
    else if (i >= 0) drop(i)
  }
  return (
    <div>
      <h3 className="sub-head">App secrets</h3>
      {secrets.map((s) => {
        const i = at(s)
        const row = rows[i] as Extra | undefined
        const error = i < 0 ? undefined : [...(errors[`extra_env.${i}.name`] ?? []), ...(errors[`extra_env.${i}.value`] ?? [])].join(' ')
        return (
          <SettingRow key={s.env} label={s.label} help={`${s.help ? `${s.help} ` : ''}${secretState(s, row)}`} error={error || undefined}
            changed={row ? row.value !== undefined : s.set}>
            <Input type="password" autoComplete="new-password" value={row?.value ?? ''} placeholder={row && row.value === undefined ? '•••' : undefined}
              onChange={(e) => type(s, i, e.target.value)} />
            {s.set && ( // one button, so the keyboard focus stays on it
              <Button size="sm" variant="ghost" type="button" onClick={() => (i < 0 ? put(s, i) : drop(i))}>
                {`${i < 0 ? 'Keep' : 'Remove'} ${s.label}`}
              </Button>
            )}
          </SettingRow>
        )
      })}
    </div>
  )
}

/** Free-form extra variables: a secret's value is write-only (shown as dots, replaced by typing a new one). */
export function ExtraEnvFields({ rows, errors, onChange }: { rows: Extra[]; errors: Errors; onChange: (rows: Extra[]) => void }) {
  const set = (i: number, patch: Partial<Extra>) => onChange(rows.map((r, j) => (j === i ? { ...r, ...patch } : r)))
  return (
    <div className="env-extra">
      <h3 className="sub-head">Extra environment variables</h3>
      {(errors.extra_env ?? []).map((m) => <p key={m} role="alert" className="field-error">{m}</p>)}
      {rows.map((r, i) => r.declared ? null : (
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
