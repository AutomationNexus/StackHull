import type { SettingEntry } from '..'

// On an app's own page, which has no address of its own per control: these lead to the list the app is opened from.
export default [
  { label: 'Undo the route takeover', to: '/apps', words: 'app actions external route restore' },
  { label: 'Kept credentials', to: '/apps', words: 'app stored forget delete removed secrets' },
  { label: 'Exchange (ActiveSync)', to: '/apps', words: 'stalwart mail outlook phone sync' },
] satisfies SettingEntry[]
