import { Badge } from '../ui/Badge'
import { DASH, type HealthChip } from '../../lib/observe'

/** A health chip. A dash alone says nothing to a screen reader, so it is hidden and its meaning is read out instead. */
export function HealthBadge({ chip, dot = false }: { chip: HealthChip; dot?: boolean }) {
  return (
    <Badge tone={chip.tone} dot={dot}>
      {chip.text === DASH
        ? <><span aria-hidden="true">{DASH}</span><span className="sr-only">{chip.sr ?? 'not available'}</span></>
        : chip.text}
    </Badge>
  )
}
