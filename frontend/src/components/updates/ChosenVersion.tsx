import { useState } from 'react'
import { Button } from '../ui/Button'
import { ConfirmDialog } from '../ui/ConfirmDialog'
import { Disclosure } from '../ui/Disclosure'
import { Input } from '../ui/Field'
import { SettingRow } from '../ui/SettingRow'

const numbers = (v: string) => (/^\d+(?:\.\d+)*/.exec(v)?.[0] ?? '').split('.').map(Number)

/** Only what is plain from the numbers; a pre-release and everything else is the server's to judge. */
function versionProblem(version: string, current: string): string | undefined {
  if (version.length > 40 || !/^\d+\.\d+\.\d+[A-Za-z0-9.+-]*$/.test(version)) return 'Enter a version such as 1.2.3.'
  const [a, b] = [numbers(version), numbers(current)]
  const at = a.findIndex((n, i) => n !== (b[i] ?? 0))
  if (version === current || (at >= 0 && a[at] < (b[at] ?? 0))) return `Enter a version higher than ${current}, the one that runs now.`
  return undefined
}

/** Install one release by its number, for when the newest one is not the one you want. */
export function ChosenVersion({ current, disabled, onInstall }: {
  current: string
  disabled: boolean
  /** Starts the update; what it throws is shown in the dialog. */
  onInstall: (version: string) => Promise<void>
}) {
  const [typed, setTyped] = useState('')
  const [problem, setProblem] = useState<string>()
  const [ask, setAsk] = useState(false)
  const version = typed.trim()
  const submit = () => {
    const wrong = versionProblem(version, current)
    setProblem(wrong)
    if (wrong) document.getElementById('chosen-version')?.focus()
    else setAsk(true)
  }
  return (
    <Disclosure title="Choose a specific version" summary="A release you name, higher than the one that runs now" id="specific-version">
      <form aria-label="Choose a specific version" noValidate onSubmit={(e) => { e.preventDefault(); submit() }}>
        <SettingRow label="Version" id="chosen-version" error={problem} help="A release on PyPI. Going back to an older one is not possible here; use Roll back.">
          <Input value={typed} placeholder="1.2.3" maxLength={40} autoComplete="off" spellCheck={false}
            onChange={(e) => { setProblem(undefined); setTyped(e.target.value) }} />
        </SettingRow>
        <div className="actions"><Button type="submit" disabled={disabled || !version}>Install this version</Button></div>
      </form>
      {ask && (
        <ConfirmDialog title={`Install StackHull ${version}?`} confirmLabel="Install" tone="primary"
          onConfirm={async () => { await onInstall(version); setAsk(false); setTyped('') }} onCancel={() => setAsk(false)}>
          <p>{`${current} to ${version}. The panel restarts and is away for a short while. If the new version does not start, the old one and its database are restored.`}</p>
          {numbers(version)[0] > numbers(current)[0] && <p role="note">This is a major update: read its release notes first.</p>}
        </ConfirmDialog>
      )}
    </Disclosure>
  )
}
