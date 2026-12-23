import type { Choice } from '../../../components/ui/ChoiceCards'

/** The four per-app update profiles; only `safe` turns the schedule on. */
export type Profile = 'pinned' | 'notify' | 'safe' | 'manual'

export const PROFILES: readonly Choice<Profile>[] = [
  { value: 'pinned', label: 'Pinned', help: 'Stay on the current image; StackHull stops checking it.' },
  { value: 'notify', label: 'Notify', help: 'Never applied automatically; you are told when an update is available.' },
  { value: 'safe', label: 'Safe auto', help: 'Patch and minor updates at or below the version StackHull has tested apply automatically inside the update window.' },
  { value: 'manual', label: 'Manual', help: 'Never applied automatically and never announced; check the Updates page yourself.' },
]

/** A row's `profile` is a plain string; anything but the four known values is null, and then nothing can be chosen. */
export const asProfile = (v: string | null | undefined): Profile | null =>
  PROFILES.find((p) => p.value === v)?.value ?? null
