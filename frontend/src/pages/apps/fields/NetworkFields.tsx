import { useState } from 'react'
import { api, type Schemas } from '../../../api/client'
import { useApi } from '../../../api/useApi'
import { Button } from '../../../components/ui/Button'
import { Input } from '../../../components/ui/Field'
import { LockedValue } from '../../../components/ui/LockedValue'
import { SettingRow } from '../../../components/ui/SettingRow'
import { Table, type Column } from '../../../components/ui/Table'
import { Errs } from './Field'
import { fieldErrors, message, networkOut, type Errors, type NetworkDraft, type Row } from './model'

const BIND_COLS = [['container', 'Container'], ['container_port', 'Container port'], ['proto', 'Protocol'], ['host_port', 'Host port'], ['family', 'Family']] as const

/** Static addresses, host binds and extra networks; Preview shows the diff, the page's save bar stores it and redeploys. */
export function NetworkFields({ app, stored, value, errors: refused, changed = () => false, busy, onChange }: {
  app: string
  stored: Row
  value: NetworkDraft
  /** What the last save was refused for; a preview shows its own. */
  errors: Errors
  changed?: (key: keyof NetworkDraft) => boolean
  busy: boolean
  onChange: <K extends keyof NetworkDraft>(key: K, v: NetworkDraft[K]) => void
}) {
  const [previewed, setPreviewed] = useState<{ lines?: string[]; errors?: Errors; error?: string }>({})
  const grants = useApi<Schemas['GrantList']>('/api/network/grants')
  const temporary = (grants.data?.grants ?? []).filter((g) => g.tool === app || g.app === app)
  const errors = { ...refused, ...previewed.errors }

  async function preview() {
    setPreviewed({})
    try {
      const r = await api<Schemas['NetworkPreview']>(`/api/apps/${app}/options/network/preview`, { method: 'POST', body: networkOut(stored, value) })
      setPreviewed({ lines: r.lines })
    } catch (e) {
      setPreviewed({ errors: fieldErrors(e), error: message(e) })
    }
  }
  const change = <K extends keyof NetworkDraft>(key: K, v: NetworkDraft[K]) => {
    setPreviewed({}) // it no longer shows what would be saved
    onChange(key, v)
  }
  const setBind = (i: number, k: string, v: string) =>
    change('binds', value.binds.map((b, j) => (j === i ? { ...b, [k]: k.endsWith('port') ? (v === '' ? '' : Number(v)) : v } : b)))
  const index = (b: Row) => value.binds.indexOf(b)
  const columns: Column<Row>[] = [
    ...BIND_COLS.map(([k, label]): Column<Row> => ({
      key: k, label,
      render: (b) => <Input aria-label={label} value={String(b[k] ?? '')} onChange={(e) => setBind(index(b), k, e.target.value)} />,
    })),
    {
      key: 'remove', label: '',
      render: (b) => (
        <Button size="sm" variant="ghost" aria-label={`Remove port ${index(b) + 1}`}
          onClick={() => change('binds', value.binds.filter((x) => x !== b))}>Remove</Button>
      ),
    },
  ]
  const bindErrors = Object.entries(errors).filter(([p]) => p.startsWith('network.binds.'))

  return (
    <>
      <Errs errors={errors} at="vpn.mode" />
      {(['v4', 'v6'] as const).map((f) => {
        const mapped = stored[`static_${f}`]
        if (typeof mapped === 'object' && mapped !== null) {
          return (
            <SettingRow key={f} label={`Static IP${f}`} group locked help="Each container has its own address; that can't be changed here.">
              <LockedValue>{Object.entries(mapped).map(([c, a]) => `${c}: ${String(a)}`).join(', ')}</LockedValue>
            </SettingRow>
          )
        }
        return (
          <SettingRow key={f} label={`Static IP${f}`} help="Empty: StackHull picks a free address." changed={changed(f)}
            error={errors[`network.static_${f}`]?.join(' ')} isDefault={value[f] === ''} onReset={() => change(f, '')}>
            <Input value={value[f]} placeholder="auto" onChange={(e) => change(f, e.target.value)} />
          </SettingRow>
        )
      })}
      <SettingRow label="Extra networks" help="Comma-separated network names" changed={changed('attach')} error={errors['network.attach']?.join(' ')}>
        <Input value={value.attach} onChange={(e) => change('attach', e.target.value)} />
      </SettingRow>
      <SettingRow label="Host ports" group wide changed={changed('binds')} error={errors['network.binds']?.join(' ')}
        help="Ports of this server that lead straight to the app.">
        <div className="binds">
          <Table columns={columns} rows={value.binds} rowKey={(_, i) => String(i)} empty="No host ports" />
        </div>
        {bindErrors.map(([p, ms]) => ms.map((m) => <p key={p + m} role="alert" className="field-error">{m}</p>))}
        <Button size="sm" onClick={() => change('binds', [...value.binds, { container: 'main', proto: 'tcp', family: 'both' }])}>Add port</Button>
      </SettingRow>
      {previewed.error && <p role="alert">{previewed.error}</p>}
      {temporary.map((g) => (
        <p key={g.id} className="muted" role="status">
          {`${g.tool} has temporary access to every app on ${g.network} until ${new Date(g.expires_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}`}
        </p>
      ))}
      {previewed.lines && (previewed.lines.length === 0 ? <p className="muted">No change.</p> : <pre className="diff" aria-label="Network changes">{previewed.lines.join('\n')}</pre>)}
      <div className="actions"><Button disabled={busy} onClick={() => void preview()}>Preview network changes</Button></div>
    </>
  )
}
