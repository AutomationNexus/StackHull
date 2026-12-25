import { useState } from 'react'
import { api, ApiError } from '../../api/client'
import { useApi } from '../../api/useApi'
import { Button } from '../ui/Button'
import { ConfirmDialog } from '../ui/ConfirmDialog'
import { EmptyState } from '../ui/EmptyState'
import { Panel } from '../ui/Panel'
import type { Backup, RestorePlan, RunOut } from './types'

/** The question before a restore, with what it would do to the live zone now. */
function RestoreQuestion({ backup, onRestore, onCancel }: { backup: Backup; onRestore: (force: boolean) => Promise<void>; onCancel: () => void }) {
  const plan = useApi<RestorePlan>(`/api/dns/backups/${backup.id}/plan`)
  const p = plan.data
  return (
    <ConfirmDialog title={`Restore ${backup.taken_at}?`} confirmLabel={p?.over_cap ? 'Restore anyway' : 'Confirm restore'} 
      confirmDisabled={!p} onConfirm={() => onRestore(p?.over_cap ?? false)} onCancel={onCancel}>
      {plan.error && <p role="alert">{plan.error}</p>}
      {!p && !plan.error && <p role="status">Reading the zone to see what this changes…</p>}
      {p && <p>{`This creates ${p.create}, changes ${p.change} and deletes ${p.delete} records in the live zone.`}</p>}
      {!!p?.deletes.length && (
        <>
          <p>Deleted, because the backup does not hold them:</p>
          <ul aria-label="Records to delete">{p.deletes.map((d, i) => <li key={`${d}-${i}`}>{d}</li>)}</ul>
        </>
      )}
      {!!p?.skipped.length && <p>{`Left as they are: ${p.skipped.length}.`}</p>}
      {p?.over_cap && <p role="alert">That is more than the write cap of a run.</p>}
      <p>Records not owned by StackHull are left alone. You confirm your password first.</p>
    </ConfirmDialog>
  )
}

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
      {confirm && refused === null && (
        <RestoreQuestion key={confirm.id} backup={confirm} onRestore={(force) => restore(confirm.id, force)} onCancel={close} />
      )}
      {confirm && refused !== null && (
        <ConfirmDialog title={`Restore ${confirm.taken_at}?`} confirmLabel="Restore anyway" onConfirm={() => restore(confirm.id, true)} onCancel={close}>
          <p role="alert">{refused}</p>
        </ConfirmDialog>
      )}
    </Panel>
  )
}
