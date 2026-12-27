import { Link } from 'react-router'
import type { Schemas } from '../../api/client'
import { Badge } from '../ui/Badge'
import { KeyValue } from '../ui/KeyValue'

export type AppFolder = Schemas['AppFolder']

const KINDS: readonly [AppFolder['kind'], string][] = [
  ['config', 'Config'], ['data', 'Data'], ['host', 'Host folders'], ['config_root', 'All app configs'],
  ['virtual', 'Virtual media'],
]

interface Props {
  folders: AppFolder[]
  installed: boolean
  /** A custom app's mounts are chosen in its own definition, not in Settings, Storage. */
  custom?: boolean
  /** Rows after the folders (the install dialog's hardlink check). */
  extra?: Parameters<typeof KeyValue>[0]['items']
}

/** The host folders an app uses and where each one appears in its containers. Read-only: it says where to change them. */
export function AppFolders({ folders, installed, custom = false, extra = [] }: Props) {
  const items = KINDS.flatMap(([kind, term]) => {
    const rows = folders.filter((f) => f.kind === kind)
    return rows.length === 0 ? [] : [{ term, value: <ul className="folder-list">{rows.map((f) => <Row key={`${f.container}:${f.target}`} folder={f} />)}</ul> }]
  })
  const storage = <Link className="inline-link" to="/settings/storage">Settings, Storage</Link>
  const hasData = folders.some((f) => f.kind === 'data')
  const hasVirtual = folders.some((f) => f.kind === 'virtual')
  return (
    <>
      {items.length === 0 && <p>This app uses none of your folders.</p>}
      {items.length + extra.length > 0 && <KeyValue label="Folders" items={[...items, ...extra]} />}
      {items.length > 0 && (
        <p className="muted">
          {custom ? <>This app's own definition sets its mounts. Config and data folders sit under the roots in {storage}.</>
            : installed ? <>The folders inside the container are fixed. The host folders come from {storage}, and stay as they are while the app is installed.{hasVirtual && ' Only the virtual media folder can change; the app follows with its next redeploy.'}</>
              : hasData ? <>To keep this app's data in another folder, add an app data source in {storage} before you install it.</>
                : <>The config folder sits under the config root in {storage}.</>}
        </p>
      )}
    </>
  )
}

function Row({ folder: f }: { folder: AppFolder }) {
  return (
    <li>
      {f.source !== null ? <code>{f.source}</code>
        : f.kind === 'virtual' && f.read_only ? <Badge>not set, not used</Badge> : <Badge tone="warn">no folder set</Badge>}
      <small className="muted">
        {'seen as '}<code>{f.target}</code>{f.container === 'main' ? '' : ` in ${f.container}`}{f.read_only ? ', read-only' : ''}
      </small>
      {f.origin === 'declared' && <Badge>own data source</Badge>}
      {f.origin === 'migrated' && <Badge>set by migration</Badge>}
    </li>
  )
}
