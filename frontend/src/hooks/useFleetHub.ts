/* Whether this host is a fleet hub, from the federation settings. False while that is unknown, and when it cannot be
   read: Fleet is then only missing from the main menu, its page stays reachable under Settings. */
import type { Schemas } from '../api/client'
import { useApi } from '../api/useApi'

export function useFleetHub(): boolean {
  const { data } = useApi<Schemas['FederationSettingsResponse']>('/api/settings/federation')
  return data?.values?.role === 'hub'
}
