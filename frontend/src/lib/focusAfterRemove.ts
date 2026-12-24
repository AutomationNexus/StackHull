/**
 * Hands the focus on before a list row goes away with the Remove button that has it: to the button of the next row, of
 * the one before when it was the last, or to `fallback` when no row is left. Call it in the button's click handler,
 * while the rows are still there. The rows need stable keys.
 */
export function focusAfterRemove(button: HTMLElement, fallback: HTMLElement | null): void {
  const row = button.closest('li')
  const next = (row?.nextElementSibling ?? row?.previousElementSibling)?.querySelector<HTMLElement>('button')
  ;(next ?? fallback)?.focus()
}
