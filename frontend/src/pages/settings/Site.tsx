import { useMemo } from 'react'
import { api, type Schemas } from '../../api/client'
import { useApi } from '../../api/useApi'
import { TextSetting } from '../../components/settings/TextSetting'
import { PageHeader } from '../../components/ui/PageHeader'
import { Panel } from '../../components/ui/Panel'
import { SettingsForm } from '../../components/ui/SaveBar'
import { useSettingsForm } from '../../hooks/useSettingsForm'

type Out = Schemas['SiteSettingsResponse']
type Values = { id: string; name: string }

/** This install's own identity: the short site id of the metrics label and the name people read. */
export function Site() {
  const site = useApi<Out>('/api/settings/site')
  return (
    <div className="stack">
      <PageHeader title="Site" summary="Name this install so a central view can tell it apart from your other sites." />
      {site.error && <p role="alert">{site.error}</p>}
      {site.data
        ? <Identity settings={site.data} onSaved={site.reload} />
        : !site.error && <Panel title="Identity" loading>{null}</Panel>}
    </div>
  )
}

/** What the API gets for a field: an empty one is unset, and an id is always lower case. */
const sent = { id: (x: string) => x.trim().toLowerCase(), name: (x: string) => x.trim() }

function Identity({ settings, onSaved }: { settings: Out; onSaved: () => void }) {
  const saved = useMemo<Values>(() => ({ id: settings.values.id ?? '', name: settings.values.name ?? '' }), [settings])
  const why = settings.read_only_reasons
  const form = useSettingsForm<Values>({
    saved,
    onSaved,
    // The API refuses a name without an id; say so before the request.
    validate: (v) => (v.name.trim() && !v.id.trim() ? { id: 'A display name needs a site id.' } : {}),
    sections: [{
      id: 'identity', label: 'Identity', keys: ['id', 'name'],
      save: async (v, changed) => {
        const now = Object.fromEntries(changed.map((k) => [k, sent[k](v[k])])) as Partial<Values>
        await api<Out>('/api/settings/site', {
          method: 'PUT', body: Object.fromEntries(Object.entries(now).map(([k, x]) => [k, x || null])),
        })
        return now
      },
    }],
  })
  return (
    <SettingsForm form={form} label="Site settings">
      <Panel title="Identity" {...form.section('identity')}
        description="A site is an independent install, never part of a cluster. The identity is local to this install; it is set when this site is wired into a central view.">
        <TextSetting id="site-id" label="Site id" {...form.row('id')} value={form.values.id} reason={why.id}
          placeholder="node-b" autoCapitalize="off" spellCheck={false}
          help="1-32 lowercase letters, digits or interior hyphens; the site label on the fleet metrics."
          onChange={(x) => form.set('id', x)} />
        <TextSetting id="site-name" label="Display name" {...form.row('name')} value={form.values.name} reason={why.name}
          placeholder="Node B" help="What people read for this site. Unset on a standalone single-host install."
          onChange={(x) => form.set('name', x)} />
      </Panel>
    </SettingsForm>
  )
}
