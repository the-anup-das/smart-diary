import { removeDrafts } from "./accountDrafts"
import type { KeyValueStore } from "./drafts"
import { clearOfflineCache } from "./offlineCache"

export const USER_KEY = "diary_user"
/** Set while it is known that nobody is signed in. After a deleted account it also holds whose it was. */
export const SIGNED_OUT_KEY = "diary_signed_out"
const DELETED = "deleted "

// For browsers that refuse to store anything.
let remembered: string | null = null
let signedOut = false
let deletedHere: string | null = null
// Counts sign-ins in this window, to recognise answers from before the latest one.
let signIns = 0

/** Whose pages the window shows. `id` is null until that is known, and never changes to somebody else's. */
export type Person = { id: string | null }

/** Whose diary this device shows, as last confirmed by the server. */
export function rememberedUser(store?: KeyValueStore): string | null {
  try {
    return (store ?? localStorage).getItem(USER_KEY) ?? remembered
  } catch {
    return remembered
  }
}

/** Nobody is signed in. Without a remembered person it can also be that nobody has been asked yet. */
export function isSignedOut(store?: KeyValueStore): boolean {
  return rememberedUser(store) === null && (signedOut || readSignedOut(store) !== null)
}

/** The person whose account was deleted on this device, until somebody signs in. */
export function deletedUser(store?: KeyValueStore): string | null {
  return deletedIn(readSignedOut(store)) ?? deletedHere
}

/** Whose account was deleted, according to a value of SIGNED_OUT_KEY. */
export const deletedIn = (mark: string | null): string | null => (mark?.startsWith(DELETED) ? mark.slice(DELETED.length) : null)

function readSignedOut(store?: KeyValueStore): string | null {
  try {
    return (store ?? localStorage).getItem(SIGNED_OUT_KEY)
  } catch {
    return null
  }
}

/**
 * The session is over. Forgets the person and what was kept for them, except their drafts, which wait for them.
 * Other tabs see it. `deleted`: whose account no longer exists.
 */
export async function forgetUser(store?: KeyValueStore, deleted?: string): Promise<void> {
  signIns++
  remembered = null
  signedOut = true
  if (deleted) {
    deletedHere = deleted
    // Here as well as in every tab: the mark below cannot be written when the storage is full.
    removeDrafts(deleted, store)
  }
  try {
    // Another tab can find the session over before the one that deleted the account says why.
    if (deleted || deletedUser(store) === null) (store ?? localStorage).setItem(SIGNED_OUT_KEY, deleted ? DELETED + deleted : "yes")
  } catch {
    // Remembered until the page is closed.
  }
  try {
    ;(store ?? localStorage).removeItem(USER_KEY)
  } catch {
    // The browser refuses access to its storage.
  }
  await clearOfflineCache()
}

/** Another tab signed the person out, which this window must not remember better. */
export function forgetHere(): void {
  signIns++
  remembered = null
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
  signedOut = false
  deletedHere = null
  try {
    const target = store ?? localStorage
    target.removeItem(SIGNED_OUT_KEY)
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

/** `answered`: the server has said so just now. Otherwise it is what this device remembers. */
export type Identity = { user: string | null; answered: boolean }

/**
 * Asks the server who is signed in. Without an answer, it is the person remembered on this device. When the
 * server says that nobody is, they are forgotten.
 */
export async function identifyUser(fetchImpl: typeof fetch = fetch, store?: KeyValueStore): Promise<Identity> {
  const before = rememberedUser(store)
  const signInsBefore = signIns
  try {
    const res = await fetchImpl("/api/users/me", { cache: "no-store", signal: AbortSignal.timeout?.(10_000) })
    const body = res.ok ? await res.json() : null
    // Someone who signed in meanwhile is newer than this answer.
    if (signIns === signInsBefore && rememberedUser(store) === before) {
      if (res.status === 401) {
        await forgetUser(store)
        return { user: null, answered: true }
      }
      if (typeof body?.id === "string") {
        if (body.id !== before) await remember(body.id, store)
        return { user: body.id, answered: true }
      }
    }
  } catch {
    // The server cannot be reached.
  }
  return { user: rememberedUser(store), answered: false }
}
