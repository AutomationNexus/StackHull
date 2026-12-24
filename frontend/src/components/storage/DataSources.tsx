import { useState, type InputHTMLAttributes } from 'react'
import { api, fieldMessage, type Schemas } from '../../api/client'
import { useAction } from '../../api/useAction'
import { useApi } from '../../api/useApi'
import { FormDialog } from '../settings/FormDialog'
import { Badge } from '../ui/Badge'
import { Button } from '../ui/Button'
import { ConfirmDialog } from '../ui/ConfirmDialog'
import { Disclosure } from '../ui/Disclosure'
import { EmptyState } from '../ui/EmptyState'
import { Field, Input, Select } from '../ui/Field'
import { LockedValue } from '../ui/LockedValue'
import { Panel } from '../ui/Panel'

type Paths = Schemas['PathsSettingsResponse']
type Requirement = Schemas['MountRequirement']
type Policy = 'required_external' | 'optional_external'

interface Bind {
  /** The `app:<app>:<container>:<target>` key. */
  key: string
  app: string
  container: string
  target: string
  requirement: Requirement
}

/** Split an app-bind key; null for a root declaration (`data_root` …) or anything malformed. */
function asBind(key: string, requirement: Requirement): Bind | null {
  const parts = key.split(':')
  if (parts.length !== 4 || parts[0] !== 'app') return null
  return { key, app: parts[1], container: parts[2], target: parts[3], requirement }
}

const POLICY_LABEL: Record<string, string> = { required_external: 'required', optional_external: 'optional' }

const policyOptions = [
  { value: 'required_external', label: 'Required: must be there and match its identity' },
  { value: 'optional_external', label: 'Optional: may be missing' },
]

/** `fstype ext4, major:minor 8:1, source /dev/sdX, root /` — only the identity fields that are set. */
function identityText(requirement: Requirement): string | null {
  const found = [
    requirement.identity?.fstype && `fstype ${requirement.identity.fstype}`,
    requirement.identity?.major_minor && `major:minor ${requirement.identity.major_minor}`,
    requirement.identity?.source && `source ${requirement.identity.source}`,
    requirement.identity?.root && `root ${requirement.identity.root}`,
  ].filter(Boolean)
  return found.length > 0 ? found.join(', ') : null
}

const blank = (value: string) => value.trim() === ''

/** Drop the blank strings from an alias object, so an unset optional field is absent, never "". */
function present<T extends Record<string, string>>(values: T): Partial<T> {
  return Object.fromEntries(Object.entries(values).filter(([, v]) => !blank(v))) as Partial<T>
}

/**
 * App data sources: the `app:<app>:<container>:<target>` binds that send one container a host directory
 * instead of the data root. The API refuses a change while the app is installed, so those rows have no
 * Edit or Remove; when the app list can't be read the buttons stay and the API decides.
 */
export function DataSources({ paths, onSaved }: { paths: Paths; onSaved: () => void }) {
  const mounts = paths.values.mounts ?? {}
  const binds = Object.entries(mounts)
    .map(([key, requirement]) => asBind(key, requirement))
    .filter((b): b is Bind => b !== null)
    .sort((a, b) => a.key.localeCompare(b.key))
  const apps = useApi<Schemas['AppList']>('/api/apps')
  const installed = new Set((apps.data?.apps ?? []).filter((a) => a.installed).map((a) => a.id))
  const [removing, setRemoving] = useState<Bind | null>(null)
  const [editing, setEditing] = useState<Bind | 'new' | null>(null)

  // Removing a key is the same PUT as an edit: the whole merged map, with this one key left out.
  const remove = async (key: string) => {
    const next = { ...mounts }
    delete next[key]
    await api('/api/settings/paths', { method: 'PUT', body: { mounts: next } })
    setRemoving(null)
    onSaved()
  }

  return (
    <Panel id="app-data-sources" title="App data sources"
      description="Give one app container a folder of this host instead of the data root. This can't change while the app is installed; remove the app first."
      actions={<Button onClick={() => setEditing('new')}>Add data source</Button>}>
      {binds.length === 0
        ? <EmptyState title="No app data sources yet.">Every app uses the data root.</EmptyState>
        : (
          <ul className="nu-list" aria-label="App data sources">
            {binds.map((b) => {
              const identity = identityText(b.requirement)
              return (
                <li key={b.key} className="nu-row">
                  <div className="nu-head">
                    <strong className="nu-name">{b.app}</strong>
                    <span className="muted">{b.container}</span>
                    <Badge>{POLICY_LABEL[b.requirement.policy] ?? b.requirement.policy}</Badge>
                    {installed.has(b.app)
                      ? <span className="nu-end muted"><LockedValue>App is installed</LockedValue></span>
                      : (
                        <span className="nu-end row-actions">
                          <Button size="sm" aria-label={`Edit ${b.app} ${b.target}`} onClick={() => setEditing(b)}>Edit</Button>
                          <Button size="sm" variant="danger" aria-label={`Remove ${b.app} ${b.target}`} onClick={() => setRemoving(b)}>Remove</Button>
                        </span>
                      )}
                  </div>
                  <p className="nu-digest">{b.requirement.path ? `${b.requirement.path} → ${b.target}` : b.target}</p>
                  {identity && <p className="nu-meta muted">{identity}</p>}
                  {b.requirement.sentinel && <p className="nu-meta muted">{`must contain ${b.requirement.sentinel}`}</p>}
                </li>
              )
            })}
          </ul>
        )}
      {removing && (
        <ConfirmDialog title={`Remove ${removing.app} ${removing.target}?`} confirmLabel="Remove data source" cancelLabel="Keep"
          onConfirm={() => remove(removing.key)} onCancel={() => setRemoving(null)}>
          {`${removing.app} ${removing.container} goes back to the data root at ${removing.target}. No files are deleted.`}
        </ConfirmDialog>
      )}
      {editing !== null && (
        <DataSourceDialog entry={editing === 'new' ? null : editing} mounts={mounts}
          onSaved={() => { setEditing(null); onSaved() }} onCancel={() => setEditing(null)} />
      )}
    </Panel>
  )
}

/** A labelled input of the dialog. */
function Text({ id, label, help, value, onChange, ...input }: Omit<InputHTMLAttributes<HTMLInputElement>, 'onChange'> & {
  id: string; label: string; help?: string; value: string; onChange: (value: string) => void
}) {
  return (
    <Field label={label} id={`source-${id}`} help={help}>
      <Input {...input} value={value} autoCapitalize="off" spellCheck={false} onChange={(e) => onChange(e.target.value)} />
    </Field>
  )
}

function DataSourceDialog({ entry, mounts, onSaved, onCancel }: {
  entry: Bind | null
  mounts: Record<string, Requirement>
  onSaved: () => void
  onCancel: () => void
}) {
  const identity = entry?.requirement.identity
  const initialPolicy = entry?.requirement.policy === 'required_external' ? 'required_external' : 'optional_external'
  const [app, setApp] = useState(entry?.app ?? '')
  const [container, setContainer] = useState(entry?.container ?? 'main')
  const [target, setTarget] = useState(entry?.target ?? '')
  const [path, setPath] = useState(entry?.requirement.path ?? '')
  const [policy, setPolicy] = useState<Policy>(initialPolicy)
  const [sentinel, setSentinel] = useState(entry?.requirement.sentinel ?? '')
  const [fstype, setFstype] = useState(identity?.fstype ?? '')
  const [majorMinor, setMajorMinor] = useState(identity?.major_minor ?? '')
  const [source, setSource] = useState(identity?.source ?? '')
  const [root, setRoot] = useState(identity?.root ?? '')
  const [noIdentity, setNoIdentity] = useState(false)
  const { error, failure, pending, run } = useAction()
  const mountsError = fieldMessage(failure, 'mounts')
  // a new bind is a data source; an existing bind without a path is a config bind, which takes none
  const pathRequired = entry === null || Boolean(entry.requirement.path)

  const save = () => {
    const missing = policy === 'required_external' && [fstype, majorMinor, source, root].every(blank)
    setNoIdentity(missing)
    if (missing) return
    void run(async () => {
      const requirement: Requirement = { policy }
      if (!blank(path)) requirement.path = path.trim()
      if (!blank(sentinel)) requirement.sentinel = sentinel.trim()
      const id = present({ fstype, major_minor: majorMinor, source, root })
      if (Object.keys(id).length > 0) requirement.identity = id
      const key = `app:${app.trim().toLowerCase()}:${container.trim().toLowerCase()}:${target.trim()}`
      const next = { ...mounts }
      if (entry) delete next[entry.key]  // an edit replaces its key when app, container or target changed
      next[key] = requirement
      await api('/api/settings/paths', { method: 'PUT', body: { mounts: next } })
      onSaved()
    })
  }

  return (
    <FormDialog title={entry ? 'Edit data source' : 'Add data source'} submitLabel="Save data source" wide busy={pending}
      error={noIdentity ? 'A required source needs at least one field under Mount identity, so StackHull can tell the right mount from another one.' : mountsError ?? error} onSubmit={save} onCancel={onCancel}>
      <Text id="app" label="App" value={app} placeholder="immich" required help="The app's id, in lower case." onChange={setApp} />
      <Text id="container" label="Container" value={container} placeholder="main" required onChange={setContainer} />
      <Text id="target" label="Target directory" value={target} placeholder="/homeserver/data" required
        help="The path inside the container, for example /homeserver/data." onChange={setTarget} />
      <Text id="path" label="Source path on this host" value={path} placeholder="/mnt/immich" required={pathRequired}
        help={pathRequired
          ? 'A full path on this host; the container gets it at the target instead of the data root.'
          : 'A bind without a source path is a config bind; leave it empty unless the target is a data mount.'}
        onChange={setPath} />
      <Field label="Policy" id="source-policy" help="With a required source the app does not install or start while the mount is missing or is another one. An optional one may be missing. StackHull never mounts anything itself.">
        <Select options={policyOptions} value={policy} onChange={(e) => setPolicy(e.target.value as Policy)} />
      </Field>
      <Text id="sentinel" label="Sentinel" value={sentinel} placeholder="optional"
        help="A folder that must exist inside the mount; optional." onChange={setSentinel} />
      <Disclosure title="Mount identity" summary={policy === 'required_external' ? 'fill in at least one' : 'optional'}
        open={identity !== undefined && identity !== null}>
        <Text id="fstype" label="Filesystem type" value={fstype} placeholder="nfs4" onChange={setFstype} />
        <Text id="majmin" label="Device numbers" value={majorMinor} placeholder="8:1"
          help="From `findmnt -no MAJ:MIN <path>`." onChange={setMajorMinor} />
        <Text id="source" label="Mounted source" value={source} placeholder="nas.example.com:/export" onChange={setSource} />
        <Text id="root" label="Root inside the source" value={root} placeholder="/" onChange={setRoot} />
      </Disclosure>
    </FormDialog>
  )
}
