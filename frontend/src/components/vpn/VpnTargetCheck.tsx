import { useState } from 'react'
import { fieldMessage, post, type Schemas } from '../../api/client'
import { useAction } from '../../api/useAction'
import { Button } from '../ui/Button'
import { Disclosure } from '../ui/Disclosure'
import { Input } from '../ui/Field'
import { SettingRow } from '../ui/SettingRow'

/** The server's own pattern (api/routers/vpn.py: VpnVerifyIn), with the port held to its range. */
function targetProblem(value: string): string | undefined {
  const port = /^[A-Za-z0-9.\-:[\]_]{1,253}:(\d{1,5})$/.exec(value)?.[1]
  if (port === undefined) return 'Enter a host and a port, like example.com:443. An IPv6 address goes in brackets.'
  return Number(port) < 1 || Number(port) > 65535 ? 'The port is a number from 1 to 65535.' : undefined
}

/** The leak check with an address of your own, for a VPN whose tunnel names none and for which that part is skipped. */
export function VpnTargetCheck({ disabled, onStarted }: { disabled: boolean; onStarted: (jobId: number) => void }) {
  const [target, setTarget] = useState('')
  const [problem, setProblem] = useState<string>()
  const { error, failure, pending, run } = useAction()
  const refused = fieldMessage(failure, 'target')
  const check = () => {
    const wrong = targetProblem(target.trim())
    setProblem(wrong)
    if (wrong) return document.getElementById('vpn-test-target')?.focus()
    void run(async () => onStarted((await post<Schemas['JobAccepted']>('/api/vpn/verify', { target: target.trim() })).job_id))
  }
  return (
    <Disclosure title="Check for leaks with your own test address" summary="For when the check skips the part that tries to go around the tunnel" id="vpn-target-check">
      <form aria-label="Check for leaks with your own test address" noValidate onSubmit={(e) => { e.preventDefault(); check() }}>
        <SettingRow label="Test address" id="vpn-test-target" error={problem ?? refused}
          help="The check tries to reach this address around the tunnel, and that has to fail. Use a host that is always up, like example.com:443. It is not saved.">
          <Input value={target} placeholder="example.com:443" autoComplete="off" autoCapitalize="off" spellCheck={false}
            onChange={(e) => { setProblem(undefined); setTarget(e.target.value) }} />
        </SettingRow>
        {error && !refused && <p role="alert">{error}</p>}
        <div className="actions"><Button type="submit" busy={pending} disabled={disabled || !target.trim()}>Check with this address</Button></div>
      </form>
    </Disclosure>
  )
}
