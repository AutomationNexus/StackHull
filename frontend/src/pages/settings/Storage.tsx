import { useMemo, useState } from 'react'
import { api, post, type Schemas } from '../../api/client'
import { useAction } from '../../api/useAction'
import { useApi } from '../../api/useApi'
import { JobView } from '../../components/JobView'
import { TextSetting } from '../../components/settings/TextSetting'
import { DataSources } from '../../components/storage/DataSources'
import { MediaEditor } from '../../components/storage/MediaEditor'
import { StorageChecks } from '../../components/storage/StorageChecks'
import { Button } from '../../components/ui/Button'
import { ConfirmDialog } from '../../components/ui/ConfirmDialog'
import { Toggle } from '../../components/ui/Field'
import { LockedValue } from '../../components/ui/LockedValue'
import { PageHeader } from '../../components/ui/PageHeader'
import { Panel } from '../../components/ui/Panel'
import { SettingsForm } from '../../components/ui/SaveBar'
import { SettingRow } from '../../components/ui/SettingRow'
import { fieldErrors } from '../../components/updates/digest'
import { useSettingsForm } from '../../hooks/useSettingsForm'
import { useSettledPair } from '../../hooks/useSettledPair'

type Paths = Schemas['PathsSettingsResponse']
type Media = Schemas['MediaSettingsResponse']

type MediaAnswer = Schemas['MediaSettingsPutResponse']

/**
 * Settings → Storage: the folders, the owner ids and the media folders behind one save bar; then the per-app
 * sources, the storage check and the ownership jobs, which act at once and keep their own buttons.
 */
export function Storage() {
  const paths = useApi<Paths>('/api/settings/paths')
  const media = useApi<Media>('/api/settings/media')
  const [formPaths, formMedia] = useSettledPair(paths, media)
  const [jobId, setJobId] = useState<number | null>(null)
  const [running, setRunning] = useState(false)
  const error = paths.error ?? media.error
  const start = (id: number) => { setJobId(id); setRunning(true) }
  return (
    <div className="stack">
      <PageHeader title="Storage" summary="Where the apps keep their config and data, who owns it, and the media folders." />
      {error && <p role="alert">{error}</p>}
      {paths.data && media.data && formPaths && formMedia ? (
        <>
          <StorageForm paths={formPaths} media={formMedia} onSaved={() => { paths.reload(); media.reload() }} />
          <DataSources paths={paths.data} onSaved={paths.reload} />
          <Health busy={running} onJob={start} paths={paths.data} media={media.data} />
        </>
      ) : !error && <Panel title="Folders" loading>{null}</Panel>}
      {jobId !== null && <JobView key={jobId} jobId={jobId} onEnd={() => setRunning(false)} />}
    </div>
  )
}

type Values = Record<'config_root' | 'data_root' | 'backup_target' | 'virtual_root' | 'virtual_ready_collection' | 'virtual_ready_daily' | 'puid' | 'pgid' | 'umask', string>
  & Record<'categories' | 'libraries', string[]> & Record<'virtual_library' | 'virtual_ready_tag', boolean>

// core/settings.py: PathsSettings and MediaSettings
const DEFAULTS: Partial<Values> = {
  config_root: '/srv/stackhull/config', data_root: '/srv/stackhull/data', puid: '911', pgid: '911', umask: '002',
  categories: ['tv-sonarr', 'radarr', 'whisparr', 'lidarr'], libraries: ['tvshows', 'movies', 'music'], virtual_library: false,
  virtual_ready_tag: false, virtual_ready_collection: '', virtual_ready_daily: '5',
}

/** One name per line, as the API wants them: no empty lines and no spaces around a name. */
const names = (text: string) => text.split('\n').map((x) => x.trim()).filter(Boolean)

const LISTS = [
  { key: 'categories', title: 'Categories', noun: 'category', help: 'One download folder per category of the torrent client.' },
  { key: 'libraries', title: 'Libraries', noun: 'library', help: 'One folder per media library.' },
] as const

function StorageForm({ paths, media, onSaved }: { paths: Paths; media: Media; onSaved: () => void }) {
  const saved = useMemo<Values>(() => ({
    config_root: paths.values.config_root, data_root: paths.values.data_root, backup_target: paths.values.backup_target ?? '',
    virtual_root: paths.values.virtual_root ?? '', virtual_library: paths.values.virtual_library,
    virtual_ready_tag: paths.values.virtual_ready_tag, virtual_ready_collection: paths.values.virtual_ready_collection,
    virtual_ready_daily: String(paths.values.virtual_ready_daily),
    puid: String(media.values.puid), pgid: String(media.values.pgid), umask: media.values.umask,
    categories: media.values.categories, libraries: media.values.libraries,
  }), [paths, media])
  const why = { ...paths.read_only_reasons, ...media.read_only_reasons }
  const [answer, setAnswer] = useState<MediaAnswer | null>(null)
  // The API names the group, not the list: "'a/b' is not a valid category or library name".
  const [refused, setRefused] = useState<string | null>(null)

  const form = useSettingsForm<Values>({
    saved,
    defaults: DEFAULTS,
    onSaved,
    validate: (v) => ({
      ...(!v.config_root.trim() && { config_root: 'Enter a folder.' }),
      ...(!v.data_root.trim() && { data_root: 'Enter a folder.' }),
      ...(v.virtual_library && !v.virtual_root.trim() && { virtual_library: 'Set the virtual media folder first, or turn this off.' }),
      ...(v.virtual_ready_tag && !v.virtual_root.trim() && { virtual_ready_tag: 'Set the virtual media folder first, or turn this off.' }),
      ...(names(v.virtual_ready_collection).length > 2 && { virtual_ready_collection: 'Enter at most two names, one on each line.' }),
      ...(!/^([1-9]|1\d|20)$/.test(v.virtual_ready_daily.trim()) && { virtual_ready_daily: 'Enter a number from 1 to 20.' }),
      ...(!/^\d+$/.test(v.puid.trim()) && { puid: 'Enter a number, 0 or higher.' }),
      ...(!/^\d+$/.test(v.pgid.trim()) && { pgid: 'Enter a number, 0 or higher.' }),
      ...(!/^0?[0-7]{3}$/.test(v.umask.trim()) && { umask: 'Enter three digits from 0 to 7, for example 002.' }),
    }),
    sections: [
      {
        id: 'folders', label: 'Folders',
        keys: ['config_root', 'data_root', 'backup_target', 'virtual_root', 'virtual_library', 'virtual_ready_tag', 'virtual_ready_collection', 'virtual_ready_daily'],
        save: async (v, changed) => {
          const now = Object.fromEntries(changed.map((k) => [k, k === 'virtual_library' || k === 'virtual_ready_tag' ? v[k]
            : k === 'virtual_ready_collection' ? names(v[k]).join('\n') : (v[k] as string).trim()])) as Partial<Values>
          await api('/api/settings/paths', {
            method: 'PUT', body: Object.fromEntries(Object.entries(now).map(([k, x]) => [k, k === 'backup_target' || k === 'virtual_root' ? x || null : k === 'virtual_ready_daily' ? Number(x) : x])),
          })
          return now
        },
      },
      {
        id: 'owner', label: 'Owner and permissions', keys: ['puid', 'pgid', 'umask'],
        save: async (v, changed) => {
          const now = Object.fromEntries(changed.map((k) => [k, (v[k] as string).trim()])) as Partial<Values>
          await api('/api/settings/media', {
            method: 'PUT', body: Object.fromEntries(Object.entries(now).map(([k, x]) => [k, k === 'umask' ? x : Number(x)])),
          })
          return now
        },
      },
      {
        id: 'media-folders', label: 'Categories and libraries', keys: ['categories', 'libraries'],
        consequence: 'Creates the new folders. Folders you take off the list stay on disk.',
        save: async (v, changed) => {
          setAnswer(null)
          setRefused(null)
          try {
            setAnswer(await api<MediaAnswer>('/api/settings/media', {
              method: 'PUT', body: Object.fromEntries(changed.map((k) => [k, v[k]])),
            }))
          } catch (e) {
            setRefused(fieldErrors(e).media ?? null)
            throw e
          }
        },
      },
    ],
  })

  const text = (key: 'config_root' | 'data_root' | 'backup_target' | 'virtual_root' | 'virtual_ready_daily' | 'puid' | 'pgid' | 'umask', id: string, label: string, help: string) => (
    <TextSetting id={id} label={label} help={help} {...form.row(key)} value={form.values[key]} reason={why[key]}
      inputMode={key === 'puid' || key === 'pgid' || key === 'virtual_ready_daily' ? 'numeric' : undefined} autoCapitalize="off" spellCheck={false}
      onChange={(x) => form.set(key, x)} />
  )
  const collection = form.row('virtual_ready_collection')

  return (
    <SettingsForm form={form} label="Storage settings">
      <Panel title="Folders" {...form.section('folders')}>
        {text('config_root', 'config-root', 'Config root', "Every app's own settings and database, one folder per app.")}
        {text('data_root', 'data-root', 'Data root', 'Downloads and media. One filesystem for both keeps hardlinks working.')}
        {text('backup_target', 'backup-target', 'Backup target', 'Where backup sets are stored. Empty is unset.')}
        {text('virtual_root', 'virtual-root', 'Virtual media folder', 'The parent folder of streaming mounts, for example /mnt/virtual. An installed app follows a change with its next redeploy. Empty is unset.')}
        <SettingRow id="virtual-library" label="Local files first" {...form.row('virtual_library')}
          help="Plex sees a streamed title only while there is no local file of it. Clyde, when installed, restarts once when you change this.">
          <Toggle checked={form.values.virtual_library} onChange={(e) => form.set('virtual_library', e.target.checked)} />
        </SettingRow>
        <SettingRow id="virtual-ready-tag" label="Tag titles that can be streamed" {...form.row('virtual_ready_tag')}
          help="Radarr and Sonarr get the tag virtual-ready on a film or series while Mycelium has a good copy of every local file of it. Your own Maintainerr rules can ask for that tag before they delete. StackHull deletes nothing.">
          <Toggle checked={form.values.virtual_ready_tag} onChange={(e) => form.set('virtual_ready_tag', e.target.checked)} />
        </SettingRow>
        <SettingRow id="virtual-ready-collection" label="Prepare titles from a collection" {...collection}
          help="The name of one Maintainerr collection, or of one with films and one with series, each on its own line. Mycelium gets a streamed copy of their titles, and StackHull opens each copy once, so that they can get the tag. Needs the tag and Local files first. Empty is off.">
          <textarea id="virtual-ready-collection" rows={2} value={form.values.virtual_ready_collection} autoCapitalize="off" spellCheck={false}
            onChange={(e) => form.set('virtual_ready_collection', e.target.value)} aria-invalid={collection.error ? true : undefined}
            aria-describedby={collection.error ? 'virtual-ready-collection-help virtual-ready-collection-error' : 'virtual-ready-collection-help'} />
        </SettingRow>
        {text('virtual_ready_daily', 'virtual-ready-daily', 'Titles to prepare a day', 'From 1 to 20, films and series together. TorBox can block an account that adds many titles at once.')}
      </Panel>
      <Panel title="Owner and permissions" {...form.section('owner')}>
        {text('puid', 'puid', 'PUID', 'The user id the apps run as and that owns their files.')}
        {text('pgid', 'pgid', 'PGID', 'The group id, the same way.')}
        {text('umask', 'umask', 'Umask', 'Which permissions new files do not get. 002 lets the group write.')}
      </Panel>
      <Panel title="Categories and libraries" {...form.section('media-folders')}>
        {LISTS.map(({ key, title, noun, help }) => (
          <SettingRow key={key} id={key} label={title} help={why[key] ?? help} wide group locked={why[key] !== undefined} {...form.row(key)}
            onReset={why[key] === undefined ? form.row(key).onReset : undefined}>
            {why[key] !== undefined
              ? <LockedValue>{form.values[key].join(', ') || 'none'}</LockedValue>
              : (
                <MediaEditor title={title} noun={noun} items={form.values[key]}
                  onChange={(x) => { setAnswer(null); setRefused(null); form.set(key, x) }} />
              )}
          </SettingRow>
        ))}
        {refused && <p role="alert">{refused}</p>}
        {answer && (
          <div role="status">
            <p>{answer.created?.length ? `Created: ${answer.created.join(', ')}.` : 'Nothing to create.'}</p>
            {(answer.left_in_place?.length ?? 0) > 0 && <p>{`Left in place (nothing is deleted): ${answer.left_in_place.join(', ')}.`}</p>}
          </div>
        )}
      </Panel>
    </SettingsForm>
  )
}

type Job = 'ownership' | 'layout'

/** The storage check, ownership health and the layout job. Both jobs ask first: they rewrite owners and modes on disk. */
function Health({ busy, onJob, paths, media }: { busy: boolean; onJob: (id: number) => void; paths: Paths; media: Media }) {
  const [checks, setChecks] = useState<Schemas['CheckOut'][] | null>(null)
  const [cross, setCross] = useState(false)
  const [scan, setScan] = useState<Schemas['OwnershipPreview'] | null>(null)
  const [ask, setAsk] = useState<Job | null>(null)
  const { error, pending, run } = useAction()
  const probe = useAction()
  const session = useApi<Schemas['SessionInfo']>('/api/auth/session')
  // The jobs need a recent sign-in; the client asks for the password only when the last one has lapsed. The
  // sentence is fixed as the confirmation opens, so the render itself never reads the clock.
  const [askPassword, setAskPassword] = useState(true)
  const askFirst = (job: Job) => {
    const until = session.data?.reauth_valid_until
    setAskPassword(until === undefined || until === null || Date.parse(until) <= Date.now())
    setAsk(job)
  }
  const job = async (path: string, body?: unknown) => {
    onJob((await post<Schemas['JobAccepted']>(path, body)).job_id)
    setAsk(null)
  }
  const { data_root: data, config_root: config } = paths.values
  const owner = `${media.values.puid}:${media.values.pgid}`
  const password = askPassword ? 'You confirm your password first.' : 'Your recent sign-in still covers this, so no password is asked.'
  return (
    <>
      <Panel id="storage-check" title="Storage check" description="Checks the folders, free space, hardlinks and owners. It changes nothing."
        actions={
          <Button busy={probe.pending} onClick={() => void probe.run(async () => setChecks((await post<Schemas['Doctor']>('/api/settings/storage/check')).checks))}>
            Run storage check
          </Button>
        }>
        {probe.error && <p role="alert">{probe.error}</p>}
        {checks ? <StorageChecks checks={checks} /> : !probe.error && <p className="muted">Not run yet.</p>}
      </Panel>
      <Panel id="ownership" title="Ownership" description="Finds and repairs files the apps can't use because the owner is wrong.">
        <SettingRow label="Include other mounts" help="Also look inside other filesystems mounted under these folders.">
          <Toggle checked={cross} onChange={(e) => setCross(e.target.checked)} />
        </SettingRow>
        <div className="actions row">
          <Button busy={pending} onClick={() => void run(async () => setScan(await post<Schemas['OwnershipPreview']>('/api/settings/storage/ownership/preview', { cross_mounts: cross })))}>
            Preview ownership
          </Button>
          <Button disabled={busy} onClick={() => askFirst('ownership')}>Fix ownership</Button>
          <Button disabled={busy} onClick={() => askFirst('layout')}>Re-create layout</Button>
        </div>
        {error && <p role="alert">{error}</p>}
        {scan && (
          <div className="ownership-preview" role="group" aria-label="Ownership preview">
            <p>{`${scan.wrong} of ${scan.entries} entries have the wrong owner; ${scan.skipped_mounts} other mounts skipped${scan.truncated ? '; the scan stopped at its limit' : ''}.`}</p>
            <ul className="compact-rows">{scan.roots.map((r) => <li key={r.root}>{`${r.root}: ${r.wrong} of ${r.entries}`}{r.samples.length > 0 && ` (e.g. ${r.samples.join(', ')})`}</li>)}</ul>
          </div>
        )}
      </Panel>
      {ask === 'ownership' && (
        <ConfirmDialog title="Fix ownership?" confirmLabel="Confirm fix ownership" onCancel={() => setAsk(null)}
          onConfirm={() => job('/api/settings/storage/ownership', { cross_mounts: cross })}>
          <p>{`Sets the owner of every file and folder under ${data}, and of the app folders in ${config}, to ${owner}. ${cross ? 'Other mounts are included.' : 'Other mounts are left alone.'}`}</p>
          <p>{password}</p>
        </ConfirmDialog>
      )}
      {ask === 'layout' && (
        <ConfirmDialog title="Re-create the folder layout?" confirmLabel="Confirm re-create layout" onCancel={() => setAsk(null)}
          onConfirm={() => job('/api/settings/storage/layout')}>
          <p>{`Creates the missing category and library folders under ${data} as ${owner} with mode 0775, and raises the mode of existing ones that are below it. Nothing is deleted.`}</p>
          <p>{password}</p>
        </ConfirmDialog>
      )}
    </>
  )
}
