import { useState } from 'react'
import { api, fieldMessage, type Schemas } from '../../api/client'
import { useAction } from '../../api/useAction'
import { Alert } from '../ui/Alert'
import { Button } from '../ui/Button'
import { Disclosure } from '../ui/Disclosure'
import { Input, Select } from '../ui/Field'
import { SettingRow } from '../ui/SettingRow'

type Body = Schemas['PortCheck']

const PROTOS = [{ value: 'tcp', label: 'TCP' }, { value: 'udp', label: 'UDP' }]
const FAMILIES = [{ value: 'both', label: 'IPv4 and IPv6' }, { value: 'v4', label: 'IPv4' }, { value: 'v6', label: 'IPv6' }]

/** Asks the server if a host port is free. It opens nothing and stores nothing. */
export function PortCheck() {
  const [port, setPort] = useState('')
  const [proto, setProto] = useState<Body['proto']>('tcp')
  const [family, setFamily] = useState<Body['family']>('both')
  const [answer, setAnswer] = useState<{ port: string; out: Schemas['PortCheckOut'] } | null>(null)
  const { error, failure, pending, run } = useAction()
  const check = () => run(async () => {
    setAnswer(null)
    const body = { port: Number(port), proto, family } satisfies Body
    setAnswer({ port, out: await api<Schemas['PortCheckOut']>('/api/network/ports/check', { method: 'POST', body }) })
  })
  return (
    <Disclosure title="Check a port" summary="See if a host port is free before you use it" id="check-a-port">
      <form aria-label="Check a port" onSubmit={(e) => { e.preventDefault(); void check() }}>
        <SettingRow label="Port" id="check-port" error={fieldMessage(failure, 'port')}>
          <Input type="number" min={1} max={65535} required value={port} onChange={(e) => { setAnswer(null); setPort(e.target.value) }} />
        </SettingRow>
        <SettingRow label="Protocol" id="check-proto">
          <Select value={proto} options={PROTOS} onChange={(e) => { setAnswer(null); setProto(e.target.value as Body['proto']) }} />
        </SettingRow>
        <SettingRow label="IP version" id="check-family">
          <Select value={family} options={FAMILIES} onChange={(e) => { setAnswer(null); setFamily(e.target.value as Body['family']) }} />
        </SettingRow>
        {error && <p role="alert">{error}</p>}
        {answer && (answer.out.conflicts.length === 0
          ? <Alert tone="ok">{`Port ${answer.port} is free.`}</Alert>
          : (
            <Alert tone="warn">
              {`Port ${answer.port} is in use: ${answer.out.conflicts.join('; ')}.`}
              {answer.out.suggestion !== null && ` Port ${answer.out.suggestion} is free.`}
            </Alert>
          ))}
        <div className="actions"><Button type="submit" busy={pending} disabled={!port}>Check port</Button></div>
      </form>
    </Disclosure>
  )
}
