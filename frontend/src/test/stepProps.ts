import { waitFor } from '@testing-library/react'
import { expect, vi } from 'vitest'
import type { stubEventSource } from './helpers'
import { newShared, type StepProps } from '../pages/setup/steps'

/** Props for a wizard step under test; `shared` is the object the test inspects afterwards. */
export function stepProps(over: Partial<StepProps> = {}): StepProps {
  return { shared: newShared(), onDone: vi.fn(), onBack: vi.fn(), summaries: null, ...over }
}

export const check = (id: string, status = 'ok', extra: Record<string, unknown> = {}) => ({
  id, status, summary: `${id} summary`, hint: null, data: {}, ...extra,
})

/** Emit on the nth EventSource, once JobView's effect has opened it (its region renders first). */
export async function emitOn(es: ReturnType<typeof stubEventSource>, n: number, data: unknown) {
  await waitFor(() => expect(es.instances.length).toBeGreaterThan(n))
  es.instances[n].emit(data)
}
