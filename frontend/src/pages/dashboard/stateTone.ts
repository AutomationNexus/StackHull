import type { Tone } from '../../components/ui/Badge'

/** The dot of an app's state word (the word always sits beside it). */
export const STATE_TONE: Record<string, Tone> = { running: 'ok', partial: 'warn', stopped: 'fail', absent: 'info' }
