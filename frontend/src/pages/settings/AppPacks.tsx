import { useState } from 'react'
import { api, type Schemas } from '../../api/client'
import { useApi } from '../../api/useApi'
import { Alert } from '../../components/ui/Alert'
import { Badge } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { ConfirmDialog } from '../../components/ui/ConfirmDialog'
import { EmptyState } from '../../components/ui/EmptyState'
import { PageHeader } from '../../components/ui/PageHeader'
import { Panel } from '../../components/ui/Panel'

/** Settings → App packs (Phase 2): the packs the service loaded at start-up, each pinned to the SHA-256 tree
    digest an operator approved. Adding and trusting a pack is a shell operation (`hull pack add`), so the file
    never travels through the panel; removal is the one mutating action here, and it is re-authenticated. */
export function AppPacks() {
  const list = useApi<Schemas['PacksOut']>('/api/packs')
  const [removing, setRemoving] = useState<Schemas['PacksOut']['packs'][number] | null>(null)
  const remove = async (id: string) => {
    await api(`/api/packs/${encodeURIComponent(id)}`, { method: 'DELETE' })
    setRemoving(null)
    list.reload()
  }
  const packs = list.data?.packs ?? []
  const problems = list.data?.problems ?? []
  return (
    <div className="stack">
      <PageHeader title="App packs" summary="App definitions added from a pack an operator trusted." />
      {list.error && <p role="alert">{list.error}</p>}
      {problems.length > 0 && (
        <Panel title="Pack problems">
          <Alert tone="fail">
            <p>These packs did not load. Fix or remove them on the host, then restart the service.</p>
            <ul>
              {problems.map((p) => <li key={p}><code>{p}</code></li>)}
            </ul>
          </Alert>
        </Panel>
      )}
      <Panel id="loaded-packs" title="Loaded packs" loading={!list.data && !list.error}
        description="A pack's hooks run as root, so every pack stays pinned to the SHA-256 digest that was approved.">
        {list.data && packs.length === 0
          ? <EmptyState title="No app packs loaded.">Add one from a shell on the server, as shown below.</EmptyState>
          : (
            <ul className="nu-list" aria-label="App packs">
              {packs.map((p) => (
                <li key={p.id} className="nu-row">
                  <div className="nu-head">
                    <strong className="nu-name">{p.name}</strong>{' '}
                    <Badge>{p.version}</Badge>{' '}
                    <Badge tone="ok" dot>trusted</Badge>
                    {p.min_manager && <span className="muted">{`needs StackHull ${p.min_manager}+`}</span>}
                    <Button size="sm" variant="danger" className="nu-end" aria-label={`Remove ${p.name}`} onClick={() => setRemoving(p)}>Remove</Button>
                  </div>
                  {p.description && <p>{p.description}</p>}
                  <p className="muted">{`Apps: ${p.apps.join(', ')}`}</p>
                  <p className="nu-digest muted"><span>{p.id}</span>{' '}<span title={p.sha256}>{`sha256 ${p.sha256.slice(0, 16)}…`}</span></p>
                  <p className="nu-digest muted">{p.path}</p>
                </li>
              ))}
            </ul>
          )}
      </Panel>
      <Panel title="Adding a pack" description="Packs are installed from a shell on the server, so the file never goes through the panel.">
        <pre className="diff" aria-label="Pack commands">{'hull pack add ./mypack\nhull pack list\nhull pack trust mypack\nhull pack remove mypack'}</pre>
        <p className="muted">Adding a pack shows its SHA-256 digest and asks before its hooks may run. Restart the service afterwards to load it: <code>systemctl restart stackhull</code>. The pack format is documented in <code>docs/app-packs.md</code>.</p>
      </Panel>
      {removing && (
        <ConfirmDialog title={`Remove ${removing.name}?`} confirmLabel="Remove pack" cancelLabel="Keep"
          onConfirm={() => remove(removing.id)} onCancel={() => setRemoving(null)}>
          Its app definitions leave the store. Removal is refused while one of its apps is installed.
        </ConfirmDialog>
      )}
    </div>
  )
}
