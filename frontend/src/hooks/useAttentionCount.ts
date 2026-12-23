import { useAttention } from './useAttention'

/** The count on "Needs attention" as the menu shows it: capped at 99+, empty at zero. */
export function useAttentionCount(): string {
  const { badge } = useAttention()
  return badge > 99 ? '99+' : badge > 0 ? String(badge) : ''
}
