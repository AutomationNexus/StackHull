import { useState } from 'react'
import { api, fieldMessage, type Schemas } from '../../api/client'
import { useAction } from '../../api/useAction'
import { useApi } from '../../api/useApi'
import { Setting } from '../../components/settings/Setting'
import { Button } from '../../components/ui/Button'
import { PageHeader } from '../../components/ui/PageHeader'
import { Panel } from '../../components/ui/Panel'

type Site = Schemas['SiteSettingsResponse']

const blank = (value: string) => value.trim() === ''

/**
 * Settings → Site: this install's identity among independent sites. The id is the `site` label on the
 * fleet metrics and the name people read; both are unset on a standalone install.
 */
export function Site() {
  const site = useApi<Site>('/api/settings/site')
  return (
    <div className="stack settings-site">
      <PageHeader title="Site"
        summary="Name this install so a central view can tell it apart from your other sites." />
      {site.error && <p role="alert">{site.error}</p>}
      {site.data ? (
        <Form site={site.data} onSaved={site.reload} />
      ) : !site.error && <Panel title="Identity" loading>{null}</Panel>}
    </div>
  )
}

function Form({ site, onSaved }: { site: Site; onSaved: () => void }) {
  const [id, setId] = useState(site.values.id ?? '')
  const [name, setName] = useState(site.values.name ?? '')
  const [saved, setSaved] = useState(false)
  const [refused, setRefused] = useState<string | null>(null)
  const { error, failure, pending, run } = useAction()

  // Only what changed; a cleared field is sent as null so the declaration is dropped, never "".
  const patch = () => {
    const out: Record<string, string | null> = {}
    const nextId = blank(id) ? null : id.trim().toLowerCase()
    const nextName = blank(name) ? null : name.trim()
    if (nextId !== (site.values.id ?? null)) out.id = nextId
    if (nextName !== (site.values.name ?? null)) out.name = nextName
    return out
  }

  const save = () =>
    run(async () => {
      const p = patch()
      // the server refuses a name without an id; catch it here so the message lands on the field
      const nextId = 'id' in p ? p.id : (site.values.id ?? null)
      const nextName = 'name' in p ? p.name : (site.values.name ?? null)
      if (nextName && !nextId) {
        setRefused('A display name needs a site id.')
        return
      }
      setRefused(null)
      if (Object.keys(p).length) await api('/api/settings/site', { method: 'PUT', body: p })
      setSaved(true)
      onSaved()
    })

  return (
    <form className="stack" onSubmit={(e) => { e.preventDefault(); void save() }}>
      <Panel title="Identity">
        <Setting label="Site id" value={id} placeholder="node-b" error={refused ?? fieldMessage(failure, 'id')}
          help="1-32 lowercase letters, digits or interior hyphens; the site label on the fleet metrics."
          onChange={(v) => { setSaved(false); setRefused(null); setId(v) }} />
        <Setting label="Display name" value={name} placeholder="Node B" error={fieldMessage(failure, 'name')}
          help="What people read for this site. Unset on a standalone single-host install."
          onChange={(v) => { setSaved(false); setRefused(null); setName(v) }} />
        <p className="muted">
          A site is an independent install, never part of a cluster. The identity is local to this
          install; it is set when this site is wired into a central view.
        </p>
      </Panel>
      <div className="save-bar">
        {error && <p role="alert">{error}</p>}
        {saved && <p role="status">Saved.</p>}
        <Button type="submit" variant="primary" busy={pending}>Save</Button>
      </div>
    </form>
  )
}
