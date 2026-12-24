import { Input } from '../ui/Field'
import { LockedValue } from '../ui/LockedValue'
import { SettingRow } from '../ui/SettingRow'

/** The gateway of the default network: a field until setup has made the network, after that text with the reason. */
export function GatewayRow({ label, id, reason, value, onChange, error, changed }: {
  label: string
  id: string
  /** Why it is locked; not set while it can still change. */
  reason?: string
  value: string
  onChange: (value: string) => void
  error?: string
  changed?: boolean
}) {
  if (reason !== undefined) {
    return (
      <SettingRow label={label} id={id} group locked help={reason}>
        <LockedValue>{value || 'First address of the subnet'}</LockedValue>
      </SettingRow>
    )
  }
  return (
    <SettingRow label={label} id={id} error={error} changed={changed}
      help="An address inside the subnet. It is fixed once the network exists. Empty takes the first address.">
      <Input value={value} placeholder="First address of the subnet" autoComplete="off" spellCheck={false} onChange={(e) => onChange(e.target.value)} />
    </SettingRow>
  )
}
