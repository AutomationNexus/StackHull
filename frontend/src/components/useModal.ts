import { useEffect, useRef } from 'react'

/** Ref for a `<dialog>` that opens modally on mount (plain `open` where `showModal` is missing). */
export function useModal() {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const d = ref.current
    if (!d || d.open) return
    if (typeof d.showModal === 'function') d.showModal()
    else d.setAttribute('open', '')
  }, [])
  return ref
}
