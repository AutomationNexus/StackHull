import { useState } from 'react'
import { api, fieldMessage, type Schemas } from '../../api/client'
import { useAction } from '../../api/useAction'
import { useApi } from '../../api/useApi'
import { Setting } from '../../components/settings/Setting'
import { Button } from '../../components/ui/Button'
import { PageHeader } from '../../components/ui/PageHeader'
import { Panel } from '../../components/ui/Panel'

type Settings = Schemas['GeneralSettingsResponse']

/**
 * Settings → General: the system-wide values every app container inherits. One time zone, one Save.
 */
export function General() {
  const settings = useApi<Settings>('/api/settings/general')
  return (
    <div className="stack nu-page">
      <PageHeader title="General" summary="System-wide values every app container inherits." />
      {settings.error && <p role="alert">{settings.error}</p>}
      {settings.data ? (
        <Form settings={settings.data} onSaved={settings.reload} />
      ) : !settings.error && <Panel title="Time zone" loading>{null}</Panel>}
    </div>
  )
}

function Form({ settings, onSaved }: { settings: Settings; onSaved: () => void }) {
  const [zone, setZone] = useState(settings.values.timezone ?? '')
  const [saved, setSaved] = useState(false)
  const { error, failure, pending, run } = useAction()
  const locked = settings.read_only.includes('timezone')

  const save = () =>
    run(async () => {
      await api('/api/settings/general', { method: 'PUT', body: { timezone: zone.trim() } })
      setSaved(true)
      onSaved()
    })

  return (
    <form className="nu-form" aria-label="General settings" onSubmit={(e) => { e.preventDefault(); void save() }}>
      <Panel title="Time zone">
        <Setting label="Time zone" value={zone} placeholder="Europe/Berlin"
          reason={settings.read_only_reasons.timezone}
          help="Every app container runs in this zone; leave the host's own zone unless you have a reason."
          error={fieldMessage(failure, 'timezone')}
          onChange={(v) => { setSaved(false); setZone(v) }} />
        <div className="save-bar">
          {error && <p role="alert">{error}</p>}
          {saved && <p role="status">Saved.</p>}
          <Button type="submit" variant="primary" busy={pending} disabled={locked}>Save</Button>
        </div>
      </Panel>
    </form>
  )
}
