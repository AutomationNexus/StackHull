import { ApiError } from '../../api/client'

/** Why an encrypted set was refused (`detail.encrypted` of the 409), or `undefined` for any other error. */
export function keyProblem(e: unknown): 'key_required' | 'wrong_key' | undefined {
  const why = e instanceof ApiError && e.code === 'conflict' ? e.detail?.encrypted : undefined
  return why === 'key_required' || why === 'wrong_key' ? why : undefined
}
