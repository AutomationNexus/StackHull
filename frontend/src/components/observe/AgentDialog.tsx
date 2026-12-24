import { useState } from 'react'
import { api, fieldMessage } from '../../api/client'
import { useAction } from '../../api/useAction'
import { EMPTY_DRAFT, KIND_LABEL, agentOf, agentPath, draftErrors, draftOf, patchOf, type AgentRow, type Draft, type Kind } from '../../lib/observe'
import { FormDialog } from '../settings/FormDialog'
import { Field, Input, Select, Toggle } from '../ui/Field'

const KIND_HELP: Record<Kind, string> = {
  node: 'A host outside StackHull, such as a Proxmox node, running its own Alloy.',
  site: 'Another StackHull site: its Alloy pushes that site’s metrics and logs.',
}

/** Add an agent, or edit one. An agent keeps its id: the id is the `agent` label on its samples. */
export function AgentDialog({ rows, initial, receiverReady, onSaved, onCancel }: {
  rows: AgentRow[]
  initial?: AgentRow['agent']
  receiverReady: boolean
  onSaved: (message: string) => void
  onCancel: () => void
}) {
  const [draft, setDraft] = useState<Draft>(() => (initial ? draftOf(initial) : EMPTY_DRAFT))
  const [errors, setErrors] = useState<Record<string, string>>({})
  const { error, failure, pending, run } = useAction()

  const set = (patch: Partial<Draft>) => { setDraft((d) => ({ ...d, ...patch })); setErrors({}) }
  const message = (key: string, field: string) => errors[key] ?? fieldMessage(failure, field)

  const submit = () =>
    run(async () => {
      const taken = new Set(rows.filter((r) => r.agent.id !== initial?.id).map((r) => r.agent.id))
      const found = draftErrors(draft, taken)
      setErrors(found)
      if (Object.keys(found).length) return
      if (initial) await api(agentPath(initial.id), { method: 'PATCH', body: patchOf(draft) })
      else await api('/api/observe/agents', { method: 'POST', body: agentOf(draft) })
      onSaved(`${initial ? 'Saved' : 'Added'} ${draft.name.trim()}.`)
    })

  return (
    <FormDialog title={initial ? `Edit ${initial.name}` : 'Add an agent'} submitLabel={initial ? 'Save agent' : 'Add agent'}
      busy={pending} error={error} wide onSubmit={() => void submit()} onCancel={onCancel}>
      <div className="observe-grid">
        <Field label="Agent id" id="observe-agent-id"
          help={initial ? 'The id labels every sample the agent pushes, so it cannot change.'
            : '1-32 lowercase letters, digits or interior hyphens. It labels every sample the agent pushes.'}
          error={message('id', 'id')}>
          <Input value={draft.id} placeholder="pve-a" disabled={Boolean(initial)}
            onChange={(e) => set({ id: e.target.value.toLowerCase() })} />
        </Field>
        <Field label="Name" id="observe-agent-name" help="What people read instead of the id." error={message('name', 'name')}>
          <Input value={draft.name} placeholder="Proxmox node A" onChange={(e) => set({ name: e.target.value })} />
        </Field>
        <Field label="Kind" id="observe-agent-kind" help={KIND_HELP[draft.kind]} error={message('kind', 'kind')}>
          <Select value={draft.kind}
            options={[{ value: 'node', label: KIND_LABEL.node }, { value: 'site', label: KIND_LABEL.site }]}
            onChange={(e) => set({ kind: e.target.value as Kind })} />
        </Field>
        <Field label="Site" id="observe-agent-site"
          help="The site label on every sample from this agent. Empty uses the agent id."
          error={message('site', 'site')}>
          <Input value={draft.site} placeholder="home" onChange={(e) => set({ site: e.target.value.toLowerCase() })} />
        </Field>
        <Field label="Ingest URL" id="observe-agent-ingest"
          help="Optional. The hub address this agent pushes to, when it is not the hub’s usual one."
          error={message('ingestUrl', 'ingest_url')}>
          <Input value={draft.ingestUrl} inputMode="url" placeholder="https://hub.example.com"
            onChange={(e) => set({ ingestUrl: e.target.value })} />
        </Field>
      </div>
      <Toggle label="Expected to push" id="observe-agent-expected" checked={draft.expected}
        onChange={(e) => set({ expected: e.target.checked })} />
      <p className="observe-note">
        An agent that is not expected is disabled: it stays listed but is never alerted on, which suits a host that
        is down on purpose. {initial ? 'Its scrapes and probes are left as they are.'
          : `A new agent has no token${receiverReady ? ' until you mint one' : ' yet'}.`}
      </p>
    </FormDialog>
  )
}
