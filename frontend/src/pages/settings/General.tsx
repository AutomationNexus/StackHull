import { useMemo } from 'react'
import { api, type Schemas } from '../../api/client'
import { useApi } from '../../api/useApi'
import { TextSetting } from '../../components/settings/TextSetting'
import { PageHeader } from '../../components/ui/PageHeader'
import { Panel } from '../../components/ui/Panel'
import { SettingsForm } from '../../components/ui/SaveBar'
import { useSettingsForm } from '../../hooks/useSettingsForm'

type Out = Schemas['GeneralSettingsResponse']
type Values = { timezone: string }

/** Settings that belong to no single page: today the one time zone every app container inherits. */
export function General() {
  const settings = useApi<Out>('/api/settings/general')
  return (
    <div className="stack">
      <PageHeader title="General" summary="Values every app container inherits." />
      {settings.error && <p role="alert">{settings.error}</p>}
      {settings.data
        ? <Defaults settings={settings.data} onSaved={settings.reload} />
        : !settings.error && <Panel title="Defaults" loading>{null}</Panel>}
    </div>
  )
}

function Defaults({ settings, onSaved }: { settings: Out; onSaved: () => void }) {
  const saved = useMemo<Values>(() => ({ timezone: settings.values.timezone ?? '' }), [settings])
  const form = useSettingsForm<Values>({
    saved,
    onSaved,
    sections: [{
      id: 'defaults', label: 'Defaults', keys: ['timezone'],
      save: async (v) => {
        const timezone = v.timezone.trim()
        await api<Out>('/api/settings/general', { method: 'PUT', body: { timezone } })
        return { timezone }
      },
    }],
  })
  return (
    <SettingsForm form={form} label="General settings">
      <Panel title="Defaults" {...form.section('defaults')}>
        <TextSetting id="timezone" label="Time zone" {...form.row('timezone')} value={form.values.timezone}
          reason={settings.read_only_reasons.timezone} placeholder="Europe/Berlin" spellCheck={false}
          help="Every app container runs in this zone; leave the host's own zone unless you have a reason."
          onChange={(x) => form.set('timezone', x)} />
      </Panel>
    </SettingsForm>
  )
}
