import { safeHref } from '../../lib/safeHref'
import { Button } from '../ui/Button'
import { useModal } from '../useModal'
import { MAJOR_NOTE, UNVERIFIED_NOTE, UNTESTED_NOTE, type ConfirmFlag, type ConfirmKind } from './versions'

const WORD: Record<ConfirmFlag, string> = { major: 'major', unverified: 'unverified', untested: 'not yet validated' }

/** "Confirm major update", "Confirm major and not yet validated update": one note per applicable flag. */
function label(kind: ConfirmKind): string {
  const words = kind.map((k) => WORD[k])
  const joined = words.length === 1 ? words[0]
    : words.length === 2 ? words.join(' and ')
      : `${words.slice(0, -1).join(', ')} and ${words.at(-1)}`
  return `Confirm ${joined} update`
}

/**
 * Confirms a manual apply that includes a major update, a move from a running version that could not be identified
 * (`unverified`: it may be a downgrade), a version above the tested ceiling (`untested`), or any combination; the
 * caller then sends the flags `allow_major` and/or `allow_untested`. One native dialog for all three.
 */
export function MajorDialog({ name, kind = ['major'], notesUrl, untested = [], onCancel, onConfirm }: {
  name: string; kind?: ConfirmKind; notesUrl?: string | null
  /** The containers an `allow_untested` acknowledgement moves (the flag is per app). */
  untested?: string[]
  onCancel: () => void; onConfirm: () => void
}) {
  const ref = useModal()
  const notes = safeHref(notesUrl)
  const has = (k: ConfirmFlag) => kind.includes(k)
  return (
    <dialog ref={ref} className="app-dialog" aria-label={label(kind)} onCancel={onCancel}>
      <h2>{`Update ${name}`}</h2>
      {has('major') && <p>{MAJOR_NOTE}</p>}
      {has('unverified') && <p>{UNVERIFIED_NOTE}</p>}
      {has('untested') && <p>{UNTESTED_NOTE}</p>}
      {has('untested') && untested.length > 0 && <p>{`This applies to: ${untested.join(', ')}.`}</p>}
      {notes && <p><a href={notes} target="_blank" rel="noopener noreferrer">Release notes</a></p>}
      <div className="actions">
        <Button onClick={onCancel}>Cancel</Button>
        <Button variant="primary" onClick={onConfirm}>
          {kind.length === 1 && has('major') ? 'Apply major update' : 'Apply anyway'}
        </Button>
      </div>
    </dialog>
  )
}
