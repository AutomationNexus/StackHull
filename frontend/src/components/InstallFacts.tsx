/* The top of the install dialog: one row per thing an operator wants to know first (address, login, files, what
   comes with it, what it connects to), in plain words. Only what the preview says: a fact it does not carry has no
   row. The exact values (every folder, link and port) are in the dialog's Details. */
import type { ReactNode } from 'react'
import type { Schemas } from '../api/client'
import type { AppFolder } from './storage/AppFolders'
import { Globe, HardDrive, Link as LinkIcon, Lock, Package } from './ui/icons'

interface Props {
  preview: Schemas['InstallPreview']
  /** The exposure in force: the operator's choice, else the preview's. */
  exposure: string
  /** The preview's address, only while its exposure is the one in force. */
  url: string
  authMode: string
  /** What the app's own login does (`loginNote`); empty for an app without one. */
  login: string
  folders: readonly AppFolder[]
  bypassPaths: readonly string[]
}

const WHERE: Record<string, { title: string; text: string }> = {
  domain: { title: 'On your domain', text: 'Opens in the browser at an address on your domain.' },
  lan: { title: 'On a port of this host', text: 'Anyone on your network can open it. The StackHull sign-in is not in front of a LAN port.' },
  internal: { title: 'No address of its own', text: 'Only other apps can reach it, not your browser.' },
}

/** Who stands at the door, for an app whose own login has nothing to say about it. */
function door(mode: string, exposure: string): string {
  if (exposure === 'internal') return ''
  if (mode === 'app') return 'Only the app’s own login, if it has one'
  if (exposure === 'lan') return 'No StackHull sign-in on a LAN port'
  return mode.startsWith('sso') ? 'Behind the StackHull sign-in' : ''
}

const joined = (names: readonly string[]) =>
  names.length < 2 ? names.join('') : `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`

export function InstallFacts({ preview, exposure, url, authMode, login, folders, bypassPaths }: Props) {
  const where = Object.hasOwn(WHERE, exposure) ? WHERE[exposure] : undefined
  const lock = login || door(authMode, exposure)
  const own = folders.filter((f) => f.container === 'main')
  const config = own.find((f) => f.kind === 'config')
  const data = own.filter((f) => f.kind !== 'config')
  const missing = folders.some((f) => f.source === null)
  const links = preview.will_connect_to
  const others = [...new Set(links.map((l) => (l.consumer === preview.app ? l.provider : l.consumer)))]
  return (
    <ul className="dlg-facts" aria-label="At a glance">
      {where && <Fact icon={<Globe />} title={url || where.title}>{where.text}</Fact>}
      {(lock || bypassPaths.length > 0) && (
        <Fact icon={<Lock />} title={lock || 'Login'}>
          {bypassPaths.length > 0 && `Without StackHull login: ${bypassPaths.join(', ')}`}
        </Fact>
      )}
      {folders.length > 0 && (
        <Fact icon={<HardDrive />} title={missing ? 'A folder is not set yet: see Details' : 'Keeps its files on this host'}>
          {[config?.source && `Settings in ${config.source}`, data.length > 0 && `uses ${data.length} more ${data.length === 1 ? 'folder' : 'folders'}`]
            .filter(Boolean).join(', ')}
        </Fact>
      )}
      {preview.missing_requires.length > 0 && (
        <Fact icon={<Package />} title={`Also installs ${joined(preview.missing_requires)}`}>It needs this to run.</Fact>
      )}
      {others.length > 0 && (
        <Fact icon={<LinkIcon />} title={`Connects to ${joined(others)}`}>
          {links.some((l) => l.mode === 'manual') ? 'Some of it is a step you do by hand: see Details.' : 'StackHull sets this up for you.'}
        </Fact>
      )}
    </ul>
  )
}

function Fact({ icon, title, children }: { icon: ReactNode; title: string; children?: ReactNode }) {
  return (
    <li>
      {icon}
      <div>
        <strong>{title}</strong>
        {children && <span>{children}</span>}
      </div>
    </li>
  )
}
