import type { SettingEntry } from '..'

export default [
  { label: 'Config root', to: '/settings/storage#config-root', words: 'folder path data' },
  { label: 'Data root', to: '/settings/storage#data-root', words: 'media folder path library' },
  { label: 'Backup target', to: '/settings/storage#backup-target', words: 'folder path' },
  { label: 'Virtual media folder', to: '/settings/storage#virtual-root', words: 'streaming mount fuse clyde mycelium share plex path' },
  { label: 'Local files first', to: '/settings/storage#virtual-library', words: 'virtual library streaming clyde mycelium plex duplicates hide' },
  { label: 'Tag titles that can be streamed', to: '/settings/storage#virtual-ready-tag', words: 'virtual ready tag maintainerr mycelium delete' },
  { label: 'Prepare titles from a collection', to: '/settings/storage#virtual-ready-collection', words: 'virtual ready maintainerr mycelium torbox copy open films series' },
  { label: 'Titles to prepare a day', to: '/settings/storage#virtual-ready-daily', words: 'virtual ready limit torbox mycelium' },
  { label: 'PUID', to: '/settings/storage#puid', words: 'owner user id uid' },
  { label: 'PGID', to: '/settings/storage#pgid', words: 'owner group id gid' },
  { label: 'Umask', to: '/settings/storage#umask', words: 'permissions mode' },
  { label: 'Categories', to: '/settings/storage#categories', words: 'downloads torrent folders' },
  { label: 'Libraries', to: '/settings/storage#libraries', words: 'media folders' },
  { label: 'App data sources', to: '/settings/storage#app-data-sources', words: 'existing data import mount' },
  { label: 'Storage check', to: '/settings/storage#storage-check', words: 'hardlinks mounts' },
  { label: 'Ownership', to: '/settings/storage#ownership', words: 'permissions chown uid gid fix layout' },
] satisfies SettingEntry[]
