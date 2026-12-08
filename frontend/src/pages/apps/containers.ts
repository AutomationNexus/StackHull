import type { Schemas } from '../../api/client'

/** The key the logs and exec routes take: `main`, or the sidecar key from `cs-<id>-<key>`. */
export const keyOf = (id: string, name: string) =>
  name === `cs-${id}` ? 'main' : name.startsWith(`cs-${id}-`) ? name.slice(`cs-${id}-`.length) : name

/** The container keys of an app, `main` first when the app lists none. */
export const containerKeys = (app: Schemas['AppDetail']) =>
  app.containers.length ? app.containers.map((c) => keyOf(app.id, c.name)) : ['main']
