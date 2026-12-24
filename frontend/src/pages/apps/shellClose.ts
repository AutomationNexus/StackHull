/** What the operator reads for each server close reason (the `reason` of the close frame, else its code). */
const CLOSED: Record<string, string> = {
  client: 'The shell ended.',
  idle: 'Closed after 15 minutes without input.',
  max: 'Closed at the 60-minute session limit.',
  disabled: 'Closed because shell access was turned off in Settings > Sign-in & security.',
  logout: 'Closed because your login ended or expired.',
  error: 'The shell failed, or the server shut down.',
  ticket: 'The ticket was refused or had expired. Reconnect to get a new one.',
  busy: 'Too many shells are open (limit 4). Close one and reconnect.',
}
const BY_CODE: Record<number, string> = {
  1000: 'client', 4001: 'idle', 4002: 'max', 4003: 'disabled', 4004: 'logout', 1011: 'error', 1008: 'ticket', 1013: 'busy',
}

export function closedMessage(code: number, reason: string): string {
  const key = reason in CLOSED ? reason : BY_CODE[code]
  return key
    ? CLOSED[key]
    : 'The server refused the connection or it was lost. Check that shell access is on and your login is current.'
}
