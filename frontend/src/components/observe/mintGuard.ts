/**
 * Which agents had a token mint cut off by leaving the page. A token is held in the dialog's own state only, so a
 * mint that was still in flight (or a token not yet copied) when the page went away is lost for good: the server
 * has made the token, nobody has seen it. This remembers the agent's id, never anything about the token, so the
 * Observe page can say so on its next visit and offer a fresh mint. It lives in this tab's memory and is gone on reload.
 */
const cutOff = new Set<string>()

export const markMintCutOff = (agentId: string): void => { cutOff.add(agentId) }
export const clearMintCutOff = (agentId: string): void => { cutOff.delete(agentId) }
export const mintsCutOff = (): string[] => [...cutOff]
