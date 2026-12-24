import { useState } from 'react'
import { api, ApiError } from '../../api/client'
import { useApi } from '../../api/useApi'
import { Button } from '../ui/Button'
import { ConfirmDialog } from '../ui/ConfirmDialog'
import { EmptyState } from '../ui/EmptyState'
import { Panel } from '../ui/Panel'
import type { Backup, RunOut } from './types'

/** Zone backups. Restore needs a recent re-auth (the client asks); a write-cap refusal offers "Restore anyway". */
export function BackupsPanel({ onChanged }: { onChanged: () => void }) {
  const list = useApi<Backup[]>('/api/dns/backups')
  const [confirm, setConfirm] = useState<Backup | null>(null)
  const [refused, setRefused] = useState<string | null>(null)
  const [message, setMessage] = useState<string | null>(null)
  async function restore(id: number, force: boolean) {
    setMessage(null)
    try {
      const r = await api<RunOut>(`/api/dns/backups/${id}/restore`, { method: 'POST', body: force ? { force: true } : {} })
      setConfirm(null)
      setRefused(null)
      setMessage(`Restored: ${r.applied} applied, ${r.failed} failed, ${r.skipped} skipped.`)
      onChanged()
    } catch (e) {
      if (e instanceof ApiError && e.status === 409 && e.detail?.status === 'refused' && !force) setRefused(e.message)
      else throw e // the dialog stays open and says why
    }
  }
  const close = () => { setConfirm(null); setRefused(null) }
  return (
    <Panel title="Backups" loading={!list.data && !list.error}>
      {list.error && <p role="alert">{list.error}</p>}
      {message && <p role="status">{message}</p>}
      {list.data?.length === 0 && <EmptyState title="No backups yet">One is taken before every write.</EmptyState>}
      {!!list.data?.length && (
        <div className="table-wrap" tabIndex={0} role="region" aria-label="DNS backups">
          <table className="table" aria-label="DNS backups">
            <thead><tr><th>Taken at</th><th>Reason</th><th>Records</th><th>Actions</th></tr></thead>
            <tbody>
              {list.data.map((b) => (
                <tr key={b.id}>
                  <td>{b.taken_at}</td>
                  <td>{b.reason}</td>
                  <td>{b.record_count}</td>
                  <td>
                    <Button size="sm" onClick={() => setConfirm(b)}>{`Restore ${b.taken_at}`}</Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {confirm && (
        <ConfirmDialog key={refused ? 'force' : 'ask'} title={`Restore ${confirm.taken_at}?`} confirmLabel={refused ? 'Restore anyway' : 'Confirm restore'}
          onConfirm={() => restore(confirm.id, refused !== null)} onCancel={close}>
          {refused ? <p role="alert">{refused}</p>
            : 'Restore the StackHull records of this backup? Records not owned by StackHull are left alone. You confirm your password first.'}
        </ConfirmDialog>
      )}
    </Panel>
  )
}
