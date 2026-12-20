import { useState } from 'react'
import { Button } from './Button'

/** Copies text and says whether it worked; the text stays selectable on screen, so copying is a convenience only. */
export function CopyButton({ text, label }: { text: string; label: string }) {
  const [state, setState] = useState<'idle' | 'copied' | 'failed'>('idle')
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text)
      setState('copied')
    } catch {
      setState('failed')
    }
  }
  return (
    <>
      <Button size="sm" aria-label={label} onClick={() => void copy()}>Copy</Button>
      {/* mounted before it speaks: a live region that appears with its text is often not announced */}
      <span role="status">
        {state === 'copied' ? 'Copied.' : state === 'failed' ? 'Could not copy; select the text and copy it by hand.' : ''}
      </span>
    </>
  )
}
