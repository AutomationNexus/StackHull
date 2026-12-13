import { useEffect, useId, useState } from 'react'
import { ApiError, type Schemas } from '../../../api/client'
import { StorageChecks } from '../../../components/storage/StorageChecks'
import { Button } from '../../../components/ui/Button'
import { Field, Input, Toggle } from '../../../components/ui/Field'
import { preflight, put, type Shared, type StepProps } from '../steps'

type Check = Schemas['CheckOut']
// The wizard's Install step queues system.setup, which creates the folders; the API's wording is for doctor.
const atInstall = (c: Check) =>
  c.hint === 'run hull setup' && (c.id === 'storage.same_device' || c.id === 'storage.hardlink') ? 'the folders are created at Install' : c.hint
type Roots = Record<string, { entries: number; wrong: number }>

export function StorageSummary({ shared }: { shared: Shared }) {
  const v = shared.values
  return (
    <p>
      Storage: config {v.config_root ?? 'default'}, data {v.data_root ?? 'default'}
      {shared.fix && ', ownership will be fixed'}.
    </p>
  )
}

export function StorageStep({ shared, onDone }: StepProps) {
  const [roots, setRoots] = useState({ config_root: '', data_root: '' })
  const [checks, setChecks] = useState<Check[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [noHardlinks, setNoHardlinks] = useState(false)
  const [fix, setFix] = useState(shared.fix)
  const id = useId()

  async function check(values: Shared['values']) {
    setError(null)
    try {
      const r = await preflight({ ...shared.values, ...values })
      setChecks(r.checks.filter((c) => c.id.startsWith('storage.')))
      setRoots((cur) => ({ config_root: cur.config_root || r.defaults.config_root, data_root: cur.data_root || r.defaults.data_root }))
    } catch (e) {
      setError(e instanceof ApiError ? e.message : 'Request failed')
    }
  }

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- the first answer carries the prefill defaults
    void check({})
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once, on mount
  }, [])

  const hard = (checks ?? []).filter((c) => c.id === 'storage.same_device' || c.id === 'storage.hardlink')
  const own = checks?.find((c) => c.id === 'storage.ownership')?.data.roots as Roots | undefined
  const counts = Object.values(own ?? {}).reduce((t, r) => ({ n: t.n + r.entries, w: t.w + r.wrong }), { n: 0, w: 0 })
  const blocked = checks === null || (hard.some((c) => c.status === 'fail') && !noHardlinks)

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault()
        put(shared, { values: { ...shared.values, ...roots }, fix })
        onDone()
      }}
    >
      <div className="setup-row">
        <Field label="Config root" id={`${id}-config`}>
          <Input value={roots.config_root} onChange={(e) => setRoots({ ...roots, config_root: e.target.value })} />
        </Field>
        <Field label="Data root" id={`${id}-data`}>
          <Input value={roots.data_root} onChange={(e) => setRoots({ ...roots, data_root: e.target.value })} />
        </Field>
        <Button onClick={() => void check(roots)}>Check</Button>
      </div>
      {error && <p role="alert">{error}</p>}
      {checks && <StorageChecks checks={checks} remedy={atInstall} />}
      {own && (
        <p className="muted">{`Ownership: ${counts.w} of ${counts.n} entries sampled have the wrong owner.`}</p>
      )}
      <div className="setup-options">
        <Toggle label="Fix ownership during setup" checked={fix} onChange={(e) => setFix(e.target.checked)} />
        {hard.some((c) => c.status === 'fail') && (
          <Toggle label="Continue without hardlinks (imports will copy)" checked={noHardlinks}
            onChange={(e) => setNoHardlinks(e.target.checked)} />
        )}
      </div>
      <div className="actions setup-foot">
        <Button type="submit" variant="primary" disabled={blocked}>Continue</Button>
      </div>
    </form>
  )
}
