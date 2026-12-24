import { RemoteAccess } from '../../components/certs/RemoteAccess'
import { PageHeader } from '../../components/ui/PageHeader'

/** Remote access: this panel served through the edge of another site. */
export function RemoteAccessPage() {
  return (
    <div className="stack">
      <PageHeader title="Remote access" summary="Reach this panel through the edge of another site." />
      <RemoteAccess />
    </div>
  )
}
