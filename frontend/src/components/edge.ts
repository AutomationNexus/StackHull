import type { Schemas } from '../api/client'

/** The `edge` block of an install preview (an app's, or a stack's once for the stack). */
export type Edge = Schemas['EdgePreview']

/** The line is shown when the install goes behind the edge. A host with no domain reads `not_needed` even though an
    app needs it: that is the "Needs a domain" flow, which says so itself, so it shows no edge line. */
export const edgeShown = (edge: Edge | null | undefined): edge is Edge =>
  edge?.needed === true && edge.state !== 'not_needed'

/** The edge cannot come up: it is running but does not answer, or something else holds its ports. The install job
    stops before it touches the app, so a dialog that knows its exposure says why instead of queueing it. */
export const edgeStuck = (edge: Edge | null | undefined): boolean =>
  edgeShown(edge) && (edge.state === 'unhealthy' || edge.action === 'repair')
