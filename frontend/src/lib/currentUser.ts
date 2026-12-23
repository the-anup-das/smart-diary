import type { KeyValueStore } from "./drafts"

const USER_KEY = "diary_user"

// For browsers that refuse to store anything.
let remembered: string | null = null

/** Whose diary this device shows, as last confirmed by the server. */
export function rememberedUser(store?: KeyValueStore): string | null {
  try {
    return (store ?? localStorage).getItem(USER_KEY) ?? remembered
  } catch {
    return remembered
  }
}

function remember(id: string | null, store?: KeyValueStore) {
  remembered = id
  try {
    const target = store ?? localStorage
    // Removed first: when the new id cannot be stored, the old one must not stay.
    target.removeItem(USER_KEY)
    if (id !== null) target.setItem(USER_KEY, id)
  } catch {
    // Remembered until the page is closed.
  }
}

/** Called when someone signs in: until the server confirms who it is, nobody's drafts are shown. */
export const forgetUser = (store?: KeyValueStore) => remember(null, store)

/** Asks the server who is signed in. Without an answer, it is the person remembered on this device. */
export async function identifyUser(fetchImpl: typeof fetch = fetch, store?: KeyValueStore): Promise<string | null> {
  try {
    const res = await fetchImpl("/api/users/me", { cache: "no-store", signal: AbortSignal.timeout?.(10_000) })
    const body = res.ok ? await res.json() : null
    if (typeof body?.id === "string") remember(body.id, store)
  } catch {
    // The server cannot be reached.
  }
  return rememberedUser(store)
}
