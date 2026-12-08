import { useState } from 'react'

/**
 * The app's logo from the manager (`GET /api/apps/{id}/icon`, same origin), or a lettered
 * placeholder when the payload says there is none or the image fails to load. The file is shown
 * through `<img>` only, never inlined, so an SVG cannot run script.
 */
export function AppIcon({ id, name, hasIcon }: { id: string; name?: string; hasIcon?: boolean }) {
  const [failed, setFailed] = useState<string | null>(null)
  if (hasIcon && failed !== id) {
    return <img className="app-icon" src={`/api/apps/${id}/icon`} alt="" onError={() => setFailed(id)} />
  }
  return <span className="app-icon" aria-hidden="true">{(name || id).charAt(0).toUpperCase()}</span>
}
