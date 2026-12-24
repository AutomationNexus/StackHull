import { useState } from 'react'
import { api, describeError, type Schemas } from '../../api/client'
import { useApi } from '../../api/useApi'
import { FormDialog } from '../../components/settings/FormDialog'
import { Badge } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { ConfirmDialog } from '../../components/ui/ConfirmDialog'
import { EmptyState } from '../../components/ui/EmptyState'
import { Field, Input } from '../../components/ui/Field'
import { PageHeader } from '../../components/ui/PageHeader'
import { Panel } from '../../components/ui/Panel'
import { fieldErrors } from '../../components/updates/digest'

type Entry = Schemas['RegistryOut']

export function Registries() {
  const list = useApi<Entry[]>('/api/registries')
  const [editing, setEditing] = useState<Entry | 'new' | null>(null)
  const [removing, setRemoving] = useState<string | null>(null)
  const remove = async (host: string) => {
    await api(`/api/registries/${encodeURIComponent(host)}`, { method: 'DELETE' })
    setRemoving(null)
    list.reload()
  }
  return (
    <div className="stack">
      <PageHeader title="Registries" summary="Logins for private image registries."
        actions={<Button variant="primary" onClick={() => setEditing('new')}>Add registry</Button>} />
      {list.error && <p role="alert">{list.error}</p>}
      <Panel id="registry-logins" title="Registry logins" loading={!list.data && !list.error}
        description="A password is never shown again after it is saved; the panel only says whether one is there.">
        {list.data?.length === 0
          ? <EmptyState title="No registry logins yet.">Add one to pull images that need a sign-in.</EmptyState>
          : (
            <ul className="nu-list" aria-label="Registries">
              {list.data?.map((r) => (
                <li key={r.host} className="nu-row">
                  <div className="nu-head">
                    <strong className="nu-name">{r.host}</strong>{' '}
                    <span className="muted">{`${r.username}, password`}</span>{' '}
                    <Badge tone={r.password_set ? 'ok' : 'warn'} dot>{r.password_set ? 'saved' : 'not set'}</Badge>
                  </div>
                  <div className="actions row">
                    <Button size="sm" aria-label={`Edit ${r.host}`} onClick={() => setEditing(r)}>Edit</Button>
                    <Button size="sm" variant="danger" aria-label={`Delete ${r.host}`} onClick={() => setRemoving(r.host)}>Delete</Button>
                  </div>
                </li>
              ))}
            </ul>
          )}
      </Panel>
      {editing !== null && (
        <EntryDialog entry={editing === 'new' ? null : editing}
          onSaved={() => { setEditing(null); list.reload() }} onCancel={() => setEditing(null)} />
      )}
      {removing !== null && (
        <ConfirmDialog title={`Delete ${removing}?`} confirmLabel="Delete login" cancelLabel="Keep"
          onConfirm={() => remove(removing)} onCancel={() => setRemoving(null)}>
          The login and its stored password are deleted. Images already pulled stay.
        </ConfirmDialog>
      )}
    </div>
  )
}

function EntryDialog({ entry, onSaved, onCancel }: { entry: Entry | null; onSaved: () => void; onCancel: () => void }) {
  const [host, setHost] = useState(entry?.host ?? '')
  const [username, setUsername] = useState(entry?.username ?? '')
  const [password, setPassword] = useState('')
  const [fields, setFields] = useState<Record<string, string>>({})
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  async function save() {
    const body = { username: username.trim(), password: password || null }
    setPassword('') // write-only: never held after the submit
    setFields({})
    setError(null)
    setBusy(true)
    try {
      await api(`/api/registries/${encodeURIComponent(host.trim())}`, { method: 'PUT', body })
      onSaved()
    } catch (e) {
      const f = fieldErrors(e)
      setFields(f)
      if (!['host', 'username', 'password'].some((k) => f[k])) setError(describeError(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <FormDialog title={entry ? `Edit ${entry.host}` : 'Add registry'} submitLabel="Save" busy={busy} error={error}
      onSubmit={() => void save()} onCancel={onCancel}>
      <Field label="Registry host" id="registry-host" error={fields.host}
        help={entry ? 'Fixed. For another host, add a new login.' : 'For example ghcr.io or registry.example.com:5000.'}>
        <Input value={host} disabled={entry !== null} autoCapitalize="off" spellCheck={false} onChange={(e) => setHost(e.target.value)} />
      </Field>
      <Field label="Username" id="registry-username" error={fields.username}>
        <Input value={username} autoComplete="off" onChange={(e) => setUsername(e.target.value)} />
      </Field>
      {/* write-only: starts empty, never prefilled, cleared on every submit */}
      <Field label={entry ? 'Password (leave empty to keep)' : 'Password'} id="registry-password" error={fields.password}>
        <Input type="password" autoComplete="new-password" value={password} required={entry === null}
          onChange={(e) => setPassword(e.target.value)} />
      </Field>
    </FormDialog>
  )
}
