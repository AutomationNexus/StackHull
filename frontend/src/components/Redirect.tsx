/* A renamed route kept working: the old address lands on `to` and keeps its query string and hash, so a
   bookmarked filter (`/audit?action=...`) or anchor still points at the same view. Rendered inside the
   authenticated routes, so an unauthenticated visit still goes to login first. */
import { Navigate, useLocation } from 'react-router'

export function Redirect({ to }: { to: string }) {
  const { search, hash } = useLocation()
  return <Navigate to={{ pathname: to, search, hash }} replace />
}
