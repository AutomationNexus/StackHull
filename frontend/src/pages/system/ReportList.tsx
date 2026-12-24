import type { Schemas } from '../../api/client'
import { Panel } from '../../components/ui/Panel'
import { when } from '../../lib/time'

export type ReportRow = Schemas['DryRunReportRow']

const problems = (n: number) => n === 0 ? 'no blockers' : `${n} ${n === 1 ? 'blocker' : 'blockers'}`

/** The stored dry-run reports, newest first: which one is shown below and used by Apply. One that Apply would refuse can't be picked and says why. */
export function ReportList({ rows, value, disabled, onPick }: {
  rows: readonly ReportRow[]
  value: string | null
  disabled: boolean
  onPick: (id: string) => void
}) {
  return (
    <Panel title="Dry-run reports" id="dry-run-reports" description="Pick the report that Apply uses. A report is good for one hour and for one run.">
      <fieldset className="mig-reports" disabled={disabled}>
        <legend className="sr-only">Report to apply</legend>
        <ul>
          {rows.map((r) => (
            <li key={r.id}>
              <label className="row">
                <input type="radio" name="dry-run-report" value={r.id} checked={r.id === value} disabled={!r.can_apply}
                  aria-describedby={r.can_apply ? undefined : `report-${r.id}-why`} onChange={() => onPick(r.id)} />
                <strong>{when(r.generated_at)}</strong>{' '}
                <span>{`${r.v1_version ? `v1 ${r.v1_version}, ` : ''}${problems(r.blocker_count)}, ${r.source === 'cli' ? 'made on the command line' : 'made in the panel'}`}</span>
              </label>
              {!r.can_apply && <small className="muted" id={`report-${r.id}-why`}>{`Can't be applied: ${r.refused_reason ?? 'the server gave no reason'}`}</small>}
            </li>
          ))}
        </ul>
      </fieldset>
    </Panel>
  )
}
