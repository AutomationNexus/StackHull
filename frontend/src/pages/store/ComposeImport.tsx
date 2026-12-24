/* Import an existing docker-compose file (Phase 5): the API parses it, the panel shows exactly what
   survived as warnings, and one service's draft is applied to the new-app form. Nothing is stored. */
import { useState } from 'react'
import { post, type Schemas } from '../../api/client'
import { useAction } from '../../api/useAction'
import { Button } from '../../components/ui/Button'
import { Disclosure } from '../../components/ui/Disclosure'
import { Field, Select } from '../../components/ui/Field'
import { draftFromDefinition, type Draft } from './customDraft'

type Imported = Schemas['ImportedService']

export function ComposeImport({ onDraft }: { onDraft: (d: Draft) => void }) {
  const [text, setText] = useState('')
  const [services, setServices] = useState<Imported[] | null>(null)
  const [warnings, setWarnings] = useState<string[]>([])
  const [pick, setPick] = useState(0)
  const { error, pending, run } = useAction()
  const chosen = services?.[pick]

  function parse() {
    void run(async () => {
      const out = await post<Schemas['ImportOut']>('/api/custom-apps/import', { compose: text })
      setServices(out.services)
      setWarnings(out.warnings)
      setPick(0)
    })
  }

  function clear() {
    setText('')
    setServices(null)
    setWarnings([])
  }

  function apply() {
    if (!chosen) return
    onDraft(draftFromDefinition(chosen.draft))
    clear()
  }

  return (
    <Disclosure title="Import a docker-compose file" summary="Have one already? Fill in this form from it.">
      <p className="muted">
        Reads a compose file into this form; nothing is installed. Named volumes, port ranges and variable
        values cannot be carried, and anything dropped is listed after the import.
      </p>
      <Field label="docker-compose.yml" id="ca-compose">
        <textarea id="ca-compose" rows={6} spellCheck={false} value={text}
          placeholder={'services:\n  app:\n    image: example.com/app:1.2'}
          onChange={(e) => { setText(e.target.value); setServices(null) }} />
      </Field>
      <div className="actions">
        <Button size="sm" onClick={parse} busy={pending} disabled={!text.trim()}>Import</Button>
        {services && <Button size="sm" variant="ghost" onClick={clear}>Clear</Button>}
      </div>
      {error && <p role="alert">{error}</p>}
      {services && (
        <>
          {warnings.map((w) => <p key={w} role="note">{w}</p>)}
          {services.length > 1 && (
            <Field label="Service to import" id="ca-import-service"
              help="One service becomes one app; repeat the import for the others.">
              <Select id="ca-import-service" value={String(pick)}
                options={services.map((s, i) => ({ value: String(i), label: s.service }))}
                onChange={(e) => setPick(Number(e.target.value))} />
            </Field>
          )}
          {chosen?.warnings.map((w) => <p key={w} role="note">{w}</p>)}
          <div className="actions">
            <Button size="sm" variant="primary" onClick={apply}>{`Use ${chosen?.service ?? 'this draft'}`}</Button>
          </div>
        </>
      )}
    </Disclosure>
  )
}
