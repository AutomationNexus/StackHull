import type { Schemas } from '../../api/client'
import { words } from '../apps/fields/model'

type In = Schemas['CustomAppIn']
type Out = Schemas['CustomAppOut']

export interface EnvRow { name: string; secret: boolean; value: string; set: boolean }
export interface MountRow { kind: 'config' | 'data' | 'host'; target: string; source: string; subpath: string; read_only: boolean }
export interface PortRow { container: string; host: string; proto: 'tcp' | 'udp' }

/** The form as typed: text stays text until it is sent, so the API (not the form) judges every value. */
export interface Draft {
  slug: string; image: string; tag: string; runs_as: In['runs_as']
  web_port: string; health_path: string
  privileged: boolean; host_network: boolean; cap_add: string
  env: EnvRow[]; mounts: MountRow[]; ports: PortRow[]
  exposure: In['exposure']; auth: In['auth']; own_login: boolean
  lc_path: string; lc_expect: string; lc_location: string
  auto_update: boolean
}

export const emptyDraft: Draft = {
  slug: '', image: '', tag: 'latest', runs_as: 'image', web_port: '', health_path: '',
  privileged: false, host_network: false, cap_add: '', env: [], mounts: [], ports: [],
  exposure: 'internal', auth: 'sso', own_login: false, lc_path: '', lc_expect: '', lc_location: '',
  auto_update: false,
}

const num = (s: string) => (s.trim() === '' ? null : Number(s))
const code = (w: string) => (/^\d+$/.test(w) ? Number(w) : w)

export function toBody(d: Draft, acknowledge: string[]): In {
  return {
    slug: d.slug, image: d.image, tag: d.tag, runs_as: d.runs_as,
    web_port: num(d.web_port), health_path: d.health_path.trim() || null,
    privileged: d.privileged, network_mode: d.host_network ? 'host' : null, cap_add: words(d.cap_add),
    // an untouched stored secret goes back as `{name, secret}` with no value: the API keeps what it has
    env: d.env.map((e) => (e.secret
      ? { name: e.name, secret: true, ...(e.value === '' ? {} : { value: e.value }) }
      : { name: e.name, secret: false, value: e.value })),
    mounts: d.mounts.map((m) => {
      if (m.kind === 'host') return { kind: 'host' as const, source: m.source, target: m.target, read_only: m.read_only }
      if (m.kind === 'data') return { kind: 'data' as const, target: m.target, read_only: m.read_only, read_only_option: false, optional: false }
      return { kind: 'config' as const, target: m.target, subpath: m.subpath.trim() || null, read_only: m.read_only }
    }),
    ports: d.ports.map((p) => ({ container: Number(p.container), host: num(p.host), proto: p.proto })),
    exposure: d.exposure, auth: d.auth, own_login: d.own_login,
    login_check: d.own_login
      ? { path: d.lc_path, expect: words(d.lc_expect).map(code), location: d.lc_location.trim() || null }
      : null,
    auto_update: d.auto_update, acknowledge,
  }
}

/** A parsed definition (docker-compose import) as a form draft: the stored mapping, minus the write-only secrets. */
export function draftFromDefinition(o: Schemas['CustomAppDefinition']): Draft {
  const lc = o.login_check
  return {
    slug: o.slug, image: o.image, tag: o.tag, runs_as: o.runs_as as Draft['runs_as'],
    web_port: o.web_port == null ? '' : String(o.web_port), health_path: o.health_path ?? '',
    privileged: o.privileged, host_network: o.network_mode === 'host', cap_add: o.cap_add.join(', '),
    env: o.env.map((e) => ({ name: e.name, secret: e.secret, value: e.value ?? '', set: false })),
    mounts: o.mounts.map((m) => ({
      kind: m.kind, target: m.target, read_only: m.read_only,
      source: m.kind === 'host' ? m.source : '', subpath: m.kind === 'config' ? (m.subpath ?? '') : '',
    })),
    ports: o.ports.map((p) => ({ container: String(p.container), host: p.host == null ? '' : String(p.host), proto: p.proto })),
    exposure: o.exposure, auth: o.auth as Draft['auth'], own_login: o.own_login,
    lc_path: lc?.path ?? '', lc_expect: (lc?.expect ?? []).join(', '), lc_location: lc?.location ?? '',
    auto_update: o.auto_update,
  }
}

export function fromOut(o: Out): Draft {
  const lc = o.login_check
  return {
    slug: o.slug, image: o.image, tag: o.tag, runs_as: o.runs_as as Draft['runs_as'],
    web_port: o.web_port == null ? '' : String(o.web_port), health_path: o.health_path ?? '',
    privileged: o.privileged, host_network: o.network_mode === 'host', cap_add: o.cap_add.join(', '),
    // a secret's value never comes back: `set` says whether the API holds one
    env: o.env.map((e) => ({ name: e.name, secret: e.secret, value: e.secret ? '' : (e.value ?? ''), set: e.set })),
    mounts: o.mounts.map((m) => ({
      kind: m.kind, target: m.target, read_only: m.read_only,
      source: m.kind === 'host' ? m.source : '', subpath: m.kind === 'config' ? (m.subpath ?? '') : '',
    })),
    ports: o.ports.map((p) => ({ container: String(p.container), host: p.host == null ? '' : String(p.host), proto: p.proto })),
    exposure: o.exposure, auth: o.auth, own_login: o.own_login,
    lc_path: lc?.path ?? '', lc_expect: (lc?.expect ?? []).join(', '), lc_location: lc?.location ?? '',
    auto_update: o.auto_update,
  }
}
