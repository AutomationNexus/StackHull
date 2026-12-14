/** The site id rule the server enforces: 1-32 lowercase letters, digits or interior hyphens. */
export const SITE_ID = /^[a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?$/

/** The same site-name rule the server enforces: 1-64 characters, no control characters. */
export function siteNameError(value: string): string | undefined {
  const text = value.trim()
  if (!text) return 'A site needs a name.'
  if (text.length > 64) return 'At most 64 characters.'
  if ([...text].some((ch) => ch.charCodeAt(0) < 32 || ch.charCodeAt(0) === 127)) {
    return 'Must not contain control characters.'
  }
  return undefined
}

/** The hub-stored token rule: 1-512 printable ASCII characters, no spaces, after trimming the paste. */
export function tokenError(value: string): string | undefined {
  const text = value.trim()
  if (!text) return 'A token is needed.'
  if (text.length > 512) return 'At most 512 characters.'
  if ([...text].some((ch) => ch.charCodeAt(0) < 33 || ch.charCodeAt(0) > 126)) {
    return 'Use printable ASCII characters without spaces.'
  }
  return undefined
}

/** The same target rule the server enforces: http(s), a host, an optional port, nothing else. */
export function targetError(value: string): string | undefined {
  const text = value.trim()
  if (!text) return 'A site needs a base URL.'
  let url: URL
  try {
    url = new URL(text)
  } catch {
    return 'Enter an http:// or https:// URL with a host.'
  }
  if (url.protocol !== 'http:' && url.protocol !== 'https:') return 'Use http:// or https://.'
  if (url.username || url.password) return 'Remove the embedded username or password.'
  if (url.pathname !== '/' || url.search || url.hash || text.includes('?') || text.includes('#')) {
    return 'Use the host only, with no path, query or fragment.'
  }
  return undefined
}
