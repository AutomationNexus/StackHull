import { useId, useState } from 'react'
import { api, fieldMessage, type Schemas } from '../../api/client'
import { useAction } from '../../api/useAction'
import { Setting } from '../settings/Setting'
import { Button } from '../ui/Button'
import { Field, Select } from '../ui/Field'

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
  { value: 'required_external', label: 'required_external - must be present and identity-matching' },
  { value: 'optional_external', label: 'optional_external - may be absent' },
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
 * instead of the data root. A bind is read-only once its app is installed (the server refuses it), so the
 * panel lets the operator add, edit and remove declarations and lets the API decide.
 */
export function DataSources({ paths, onSaved }: { paths: Paths; onSaved: () => void }) {
  const mounts = paths.values.mounts ?? {}
  const binds = Object.entries(mounts)
    .map(([key, requirement]) => asBind(key, requirement))
    .filter((b): b is Bind => b !== null)
    .sort((a, b) => a.key.localeCompare(b.key))
  const [confirm, setConfirm] = useState<string | null>(null)
  const [editing, setEditing] = useState<Bind | 'new' | null>(null)
  const { error, run } = useAction()

  // Removing a key is the same PUT as an edit: the whole merged map, with this one key left out.
  const remove = (key: string) =>
    run(async () => {
      const next = { ...mounts }
      delete next[key]
      await api('/api/settings/paths', { method: 'PUT', body: { mounts: next } })
      setConfirm(null)
      onSaved()
    })

  return (
    <div className="stack">
      {editing === null && (
        <div className="actions row">
          <Button variant="primary" onClick={() => setEditing('new')}>Add data source</Button>
        </div>
      )}
      <ul className="compact-rows" aria-label="App data sources">
        {binds.map((b) => {
          const identity = identityText(b.requirement)
          return (
            <li key={b.key}>
              <span className="row-name">{b.app}</span>
              <span className="row-detail">{b.container}</span>
              <span className="row-detail">{b.target}</span>
              {b.requirement.path && <span className="row-detail">{b.requirement.path}</span>}
              <span className="muted">{POLICY_LABEL[b.requirement.policy] ?? b.requirement.policy}</span>
              {identity && <span className="row-detail">{identity}</span>}
              {b.requirement.sentinel && <span className="row-detail">{`sentinel ${b.requirement.sentinel}`}</span>}
              <span className="row-actions">
                <Button size="sm" aria-label={`Edit ${b.app} ${b.target}`} onClick={() => setEditing(b)}>Edit</Button>
                <Button size="sm" variant="danger" aria-label={`Remove ${b.app} ${b.target}`}
                  onClick={() => setConfirm(b.key)}>Remove</Button>
              </span>
              {confirm === b.key && (
                <div className="nu-confirm" role="alertdialog" aria-label={`Remove ${b.app} ${b.target}?`}>
                  <p>{`Remove the data source for ${b.app} ${b.container} at ${b.target}? The container goes back to the data root.`}</p>
                  <div className="actions row">
                    <Button size="sm" variant="danger" onClick={() => void remove(b.key)}>Confirm remove</Button>
                    <Button size="sm" variant="ghost" onClick={() => setConfirm(null)}>Keep</Button>
                  </div>
                </div>
              )}
            </li>
          )
        })}
      </ul>
      {binds.length === 0 && <p className="muted">No app data sources yet.</p>}
      {error && <p role="alert">{error}</p>}
      <p className="muted">These binds are read-only once their app is installed; remove the app first.</p>
      <p className="muted">A new data source needs a source path; a bind without one is a config bind and takes none.</p>
      {editing !== null && (
        <DataSourceForm key={editing === 'new' ? 'new' : editing.key} entry={editing === 'new' ? null : editing}
          mounts={mounts}
          onSaved={() => { setEditing(null); onSaved() }} onCancel={() => setEditing(null)} />
      )}
    </div>
  )
}

function DataSourceForm({ entry, mounts, onSaved, onCancel }: {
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
  const policyId = useId()
  const { error, failure, pending, run } = useAction()
  const mountsError = fieldMessage(failure, 'mounts')
  // a new bind is a data source; an existing bind without a path is a config bind, which takes none
  const pathRequired = entry === null || Boolean(entry.requirement.path)

  const save = () =>
    run(async () => {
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

  return (
    <form className="stack" aria-label={entry ? 'Edit data source' : 'Add data source'}
      onSubmit={(e) => { e.preventDefault(); void save() }}>
      <Setting label="App" value={app} placeholder="immich" required help="Lowercase app id." onChange={setApp} />
      <Setting label="Container" value={container} placeholder="main" required onChange={setContainer} />
      <Setting label="Target directory" value={target} placeholder="/homeserver/data" required
        help="The path inside the container, e.g. /homeserver/data." onChange={setTarget} />
      <Setting label="Source path on this host" value={path} placeholder="/mnt/immich" required={pathRequired}
        help={pathRequired
          ? 'An absolute directory on this host; it is bound at the target instead of the data root.'
          : 'A bind without a source path is a config bind; leave it empty unless the target is a data mount.'}
        onChange={setPath} />
      <Field label="Policy" id={policyId} help="An app bind is required_external or optional_external.">
        <Select id={policyId} options={policyOptions} value={policy}
          onChange={(e) => setPolicy(e.target.value as Policy)} />
      </Field>
      <Setting label="Sentinel" value={sentinel} placeholder="optional"
        help="A directory that must exist inside the mount; optional." onChange={setSentinel} />
      <fieldset>
        <legend>Mount identity (optional)</legend>
        <Setting label="fstype" value={fstype} placeholder="nfs4" onChange={setFstype} />
        <Setting label="major:minor" value={majorMinor} placeholder="8:1"
          help="The device numbers of the mounted source, from `findmnt -no MAJ:MIN <path>`." onChange={setMajorMinor} />
        <Setting label="source" value={source} placeholder="nas.example.com:/export" onChange={setSource} />
        <Setting label="root" value={root} placeholder="/" onChange={setRoot} />
        <p className="muted">required_external needs at least one identity field.</p>
      </fieldset>
      {mountsError ? <p role="alert">{mountsError}</p> : error && <p role="alert">{error}</p>}
      <div className="save-bar">
        <Button onClick={onCancel}>Cancel</Button>
        <Button type="submit" variant="primary" busy={pending}>Save data source</Button>
      </div>
    </form>
  )
}
