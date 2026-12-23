/* Scheduled tasks: what runs on its own, when, and next. Closed by default on the Jobs page, and read only once it is
   opened. Read-only by design: run-now stays an API and CLI action, so this table has no button that acts. */
import { useState } from 'react'
import type { Schemas } from '../../api/client'
import { useApi } from '../../api/useApi'
import { Disclosure } from '../../components/ui/Disclosure'
import { Skeleton } from '../../components/ui/Skeleton'
import { Table, type Column } from '../../components/ui/Table'
import { trigger, when } from './format'
import { taskName } from './words'

const COLUMNS: Column<Schemas['ScheduleOut']>[] = [
  { key: 'name', label: 'Task', render: (s) => <span className="dash-task">{taskName(s.name)}<code>{s.name}</code></span> },
  { key: 'trigger', label: 'Runs', render: (s) => trigger(s.trigger) },
  { key: 'next_run', label: 'Next run', render: (s) => when(s.next_run) },
]

function Tasks() {
  const schedules = useApi<Schemas['ScheduleOut'][]>('/api/system/schedules', { focusRefresh: true })
  if (!schedules.data && !schedules.error) return <div aria-busy="true"><Skeleton lines={3} /></div>
  return (
    <>
      {schedules.error && <p role="alert">{schedules.error}</p>}
      {schedules.data && (
        <Table columns={COLUMNS} rows={schedules.data} rowKey={(s) => s.name} caption="Scheduled tasks" empty="Nothing is scheduled" />
      )}
    </>
  )
}

export function ScheduledTasks() {
  const [opened, setOpened] = useState(false)
  return (
    // `toggle` does not bubble, so the wrapper listens on the way down.
    <div className="dash-tasks" onToggleCapture={() => setOpened(true)}>
      <Disclosure title="Scheduled tasks" summary="What StackHull runs on its own, and when next">{opened && <Tasks />}</Disclosure>
    </div>
  )
}
