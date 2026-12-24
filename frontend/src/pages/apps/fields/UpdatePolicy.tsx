/* How an app gets its updates: one clear switch for "install by themselves", and the four profiles behind it. The
   switch is the Safe auto profile; turning it off goes back to the profile the app had, else to Notify. */
import { ChoiceCards } from '../../../components/ui/ChoiceCards'
import { Toggle } from '../../../components/ui/Field'
import { SettingRow } from '../../../components/ui/SettingRow'
import { PROFILES, type Profile } from './profile'

export function UpdatePolicy({ value, stored, changed, error, disabled, unchecked = false, onChange }: {
  /** Null while the policy is not known: nothing can be chosen then, unless `unchecked` says why. */
  value: Profile | null
  stored: Profile | null
  changed: boolean
  error?: string
  disabled: boolean
  /** The server has no update check of this app (none ran yet, or the app is pinned), so it can't tell the profile. One can be set. */
  unchecked?: boolean
  onChange: (v: Profile) => void
}) {
  const unknown = value === null && unchecked
  const off = disabled || (value === null && !unchecked)
  const back = stored !== null && stored !== 'safe' ? stored : 'notify'
  return (
    <>
      {unknown ? (
        <SettingRow label="Automatic updates" group
          help="StackHull has no update check of this app: none has run yet, or the app is pinned. Choose a profile below to set it.">
          <span className="muted">Not known</span>
        </SettingRow>
      ) : (
        <SettingRow label="Automatic updates" changed={changed} help="Tested patch and minor updates install by themselves inside the update window.">
          <Toggle checked={value === 'safe'} disabled={off} onChange={(e) => onChange(e.target.checked ? 'safe' : back)} />
        </SettingRow>
      )}
      <SettingRow label="Update profile" group wide error={error} help="What StackHull does when an update is there.">
        <ChoiceCards value={value} options={PROFILES} disabled={off} onChange={onChange} />
      </SettingRow>
    </>
  )
}
