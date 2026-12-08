import { Fragment, type ReactNode } from 'react'
import { safeHref } from '../../lib/safeHref'

/* Release notes are rendered as PLAIN TEXT (WP-234b): React text nodes only, never HTML or Markdown. A
   terminal escape or other control character is dropped, and only an https URL becomes a link. The same
   renderer shows Stackhull's own notes (Self-update) and an app's notes read from its GitHub releases (WP-250). */

export type Note = { version: string; text: string }

// C0 controls but tab and newline, DEL and C1.
// eslint-disable-next-line no-control-regex
const CONTROL = /[\x00-\x08\x0b-\x1f\x7f-\x9f]/g
const URL_RE = /(https:\/\/[^\s<>"')\]]+)/g
const WARNING = /^\s*(?:[-*>]\s*)*(?:\*\*)?(warning|caution|breaking|important|migration)\b/i
// WP-249: a breaking change or a required migration reads red; a plain warning stays amber.
const ALERT = /^\s*(?:[-*>]\s*)*(?:\*\*)?(breaking|migration)\b/i

/** Strip control characters (ESC among them) from API text. */
const plain = (s: string) => s.replace(CONTROL, '')

function linked(line: string): ReactNode {
  return line.split(URL_RE).map((part, i) => {
    if (i % 2 === 0) return <Fragment key={i}>{part}</Fragment>
    const href = safeHref(part)
    return href?.startsWith('https:') // notes link to https only
      ? <a key={i} href={href} target="_blank" rel="noopener noreferrer">{part}</a>
      : <Fragment key={i}>{part}</Fragment>
  })
}

/** One version's notes: every line is text; a line that starts a warning is highlighted. */
export function NoteText({ note }: { note: Note }) {
  const lines = plain(note.text).split('\n')
  return (
    <section className="su-note" aria-label={`Release notes ${note.version}`}>
      <h4>{note.version}</h4>
      <div className="su-note-text">
        {lines.map((line, i) => ALERT.test(line)
          ? <p key={i} className="su-note-alert" role="note"><strong>{linked(line)}</strong></p>
          : WARNING.test(line)
            ? <p key={i} className="su-note-warn" role="note"><strong>{linked(line)}</strong></p>
            : <p key={i}>{linked(line)}</p>)}
      </div>
    </section>
  )
}
