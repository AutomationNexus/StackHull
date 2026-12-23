import { useState } from 'react'
import { Link } from 'react-router'
import { api, post, type Schemas } from '../../api/client'
import { useAction } from '../../api/useAction'
import { useApi } from '../../api/useApi'
import { ChannelForm } from '../../components/notifications/ChannelForm'
import { ChannelRow } from '../../components/notifications/ChannelRow'
import { ConfirmDialog } from '../../components/ui/ConfirmDialog'
import { EmptyState } from '../../components/ui/EmptyState'
import { Button } from '../../components/ui/Button'
import { PageHeader } from '../../components/ui/PageHeader'
import { Panel } from '../../components/ui/Panel'

type Channel = Schemas['ChannelOut']

/**
 * Settings → Notifications: the channels as compact rows, with adding and editing
 * in a dialog. Secrets are write-only: the API only says whether one is stored.
 */
export function Notifications() {
  const list = useApi<Channel[]>('/api/notifications/channels')
  const catalogue = useApi<Schemas['EventOut'][]>('/api/notifications/events')
  const [editing, setEditing] = useState<Channel | 'new' | null>(null)
  const [deleting, setDeleting] = useState<Channel | null>(null)
  const [results, setResults] = useState<Record<string, { text: string, failed: boolean }>>({})
  const { error, run } = useAction()

  const test = (c: Channel) =>
    run(async () => {
      const r = await post<Schemas['SendOut']>(`/api/notifications/channels/${c.id}/test`)
      const text = r.ok ? 'Test sent' : `Test failed: ${r.error_class ?? 'error'}${r.status ? ` (${r.status})` : ''}`
      setResults((cur) => ({ ...cur, [c.id]: { text, failed: !r.ok } }))
      list.reload()
    })

  const flip = (c: Channel) =>
    run(async () => {
      await api(`/api/notifications/channels/${c.id}`, {
        method: 'PUT',
        body: { kind: c.kind, config: c.config, events: c.events, enabled: !c.enabled, secrets: {} },
      })
      list.reload()
    })

  const remove = async (c: Channel) => {
    await api(`/api/notifications/channels/${c.id}`, { method: 'DELETE' })
    setDeleting(null)
    list.reload()
  }

  const loadError = list.error ?? catalogue.error
  return (
    <div className="stack nu-page">
      <PageHeader
        title="Notifications"
        summary="Where the panel sends its events, and which events each channel gets."
        actions={catalogue.data && (
          <Button variant="primary" onClick={() => setEditing('new')}>Add channel</Button>
        )}
      />
      {loadError && <p role="alert">{loadError}</p>}
      {error && <p role="alert">{error}</p>}
      <Panel title="Channels" id="channels" loading={!list.data && !list.error}>
        <ul className="nu-list" aria-label="Channels">
          {list.data?.map((c) => (
            <ChannelRow key={c.id} channel={c} result={results[c.id]}
              onFlip={() => void flip(c)} onEdit={() => setEditing(c)} onTest={() => void test(c)}
              onDelete={() => setDeleting(c)} />
          ))}
        </ul>
        {list.data?.length === 0 && <EmptyState title="No channels yet">Add one to get a message when something fails or needs you.</EmptyState>}
      </Panel>
      <p className="muted">
        When this site has a name or id set, notification titles are prefixed with it (for example{' '}
        <code>[HomeServer] Certificate failed: default</code>, or <code>[node-b]</code> when only the id is set)
        so you know which site sent them. Set the name and id in{' '}
        <Link to="/settings/site">Settings → Site</Link>. Each site has its own channels; they are never
        synced between sites.
      </p>
      {editing !== null && catalogue.data && (
        <ChannelForm channel={editing === 'new' ? null : editing} events={catalogue.data}
          onSaved={() => { setEditing(null); list.reload() }} onCancel={() => setEditing(null)} />
      )}
      {deleting && (
        <ConfirmDialog title={`Delete ${deleting.id}?`} confirmLabel="Confirm delete" cancelLabel="Keep" tone="danger"
          onConfirm={() => remove(deleting)} onCancel={() => setDeleting(null)}>
          {`Delete ${deleting.id} and its stored secrets?`}
        </ConfirmDialog>
      )}
    </div>
  )
}
