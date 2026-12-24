import { Link } from 'react-router'
import { PageHeader } from '../components/ui/PageHeader'

/**
 * The page for an address that is no page. It is a route inside the signed-in shell, so the nav is there to
 * get back and an anonymous visitor meets the sign-in gate first, like on any other address. It is not a lazy
 * chunk: a mistyped address should answer at once, and the shell already provides the `main` landmark.
 */
export function NotFound() {
  return (
    <>
      <PageHeader
        title="Page not found"
        summary="StackHull has no page at this address. It may have been renamed, or the link may be mistyped."
      />
      <p><Link className="btn btn-primary" to="/">Go to the dashboard</Link></p>
    </>
  )
}
