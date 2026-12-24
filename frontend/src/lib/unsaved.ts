/* What the page in view would lose, in the words of its leave question. LeaveGuard registers it; whatever ends the page
   without a move the router can hold back (log out) asks with the same words. */
const guards = new Set<{ message: string }>()

export function markUnsaved(message: string): () => void {
  const mark = { message }
  guards.add(mark)
  return () => { guards.delete(mark) }
}

/** The message of the page's unsaved edits, or undefined when there are none. */
export function unsavedMessage(): string | undefined {
  return [...guards].at(-1)?.message
}
