import type { KeyValueStore } from "./drafts"
import { clearOfflineCache } from "./offlineCache"

export const USER_KEY = "diary_user"

// For browsers that refuse to store anything.
let remembered: string | null = null
// Counts sign-ins in this window, to recognise answers from before the latest one.
let signIns = 0

/** Whose diary this device shows, as last confirmed by the server. */
export function rememberedUser(store?: KeyValueStore): string | null {
  try {
    return (store ?? localStorage).getItem(USER_KEY) ?? remembered
  } catch {
    return remembered
  }
}

/** Called with the id a sign-in returns, or null when it is not known: then nobody's drafts are shown. */
export function rememberUser(id: string | null, store?: KeyValueStore): Promise<void> {
  signIns++
  return remember(id, store)
}

/** Resolves once the next person can no longer be shown anything that was kept for the one before. */
async function remember(id: string | null, store?: KeyValueStore): Promise<void> {
  const isSomeoneElse = id !== null && id !== rememberedUser(store)
  remembered = id
  try {
    const target = store ?? localStorage
    if (target.getItem(USER_KEY) !== id) {
      // Removed first: when the new id cannot be stored, the old one must not stay.
      target.removeItem(USER_KEY)
      if (id !== null) target.setItem(USER_KEY, id)
    }
  } catch {
    // Remembered until the page is closed.
  }
  if (isSomeoneElse) await clearOfflineCache()
}

/** Asks the server who is signed in. Without an answer, it is the person remembered on this device. */
export async function identifyUser(fetchImpl: typeof fetch = fetch, store?: KeyValueStore): Promise<string | null> {
  const before = rememberedUser(store)
  const signInsBefore = signIns
  try {
    const res = await fetchImpl("/api/users/me", { cache: "no-store", signal: AbortSignal.timeout?.(10_000) })
    const body = res.ok ? await res.json() : null
    // Someone who signed in meanwhile is newer than this answer.
    if (typeof body?.id === "string" && signIns === signInsBefore && rememberedUser(store) === before) {
      if (body.id !== before) await remember(body.id, store)
    }
  } catch {
    // The server cannot be reached.
  }
  return rememberedUser(store)
}
