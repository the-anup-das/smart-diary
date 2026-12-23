import { forgetUser } from "./currentUser"
import type { KeyValueStore } from "./drafts"
import { savers } from "./savers"

const SEND_FOR_MS = 3000

/** `session_ended`: the server no longer knew this session, so it could not end the other ones. */
export type SignOutResult = "signed_out" | "cancelled" | "session_ended" | "failed" | "unreachable"

/**
 * Ends the session on this browser, or on every device. Unsaved text is sent first; `confirm` is asked
 * when some is left. It stays in its writer's drafts, and nothing is sent for them until they are back. After
 * that this page is left, and so are the ones in other tabs.
 */
export async function signOut(opts: {
  everywhere: boolean
  confirm: () => boolean
  sendUnsaved?: () => Promise<boolean>
  leave?: () => void
  fetchImpl?: typeof fetch
  store?: KeyValueStore
}): Promise<SignOutResult> {
  const { everywhere, confirm, fetchImpl = fetch, store } = opts
  const { sendUnsaved = () => savers.sendAll(SEND_FOR_MS), leave = () => savers.signedOut() } = opts
  if ((await sendUnsaved()) && !confirm()) return "cancelled"
  try {
    const res = await fetchImpl(everywhere ? "/api/auth/logout-all" : "/api/auth/logout", {
      method: "POST",
      signal: AbortSignal.timeout?.(20_000),
    })
    if (!res.ok) return res.status === 401 ? "session_ended" : "failed"
  } catch {
    return "unreachable"
  }
  // Only now: other tabs close their pages when they see this, and would open them again in a live session.
  await forgetUser(store)
  leave()
  return "signed_out"
}
