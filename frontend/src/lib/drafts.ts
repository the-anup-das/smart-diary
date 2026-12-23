import { resolveConflict } from "./conflict"
import { localDay } from "./day"

export type Draft = {
  content: string
  baseVersion: number | null
  savedAt: number
  /** The server's text at `baseVersion`. */
  base?: string
  /** Earlier texts that were sent without an answer, so the server may hold one of them. */
  pending?: string[]
}
export type KeyValueStore = Pick<Storage, "getItem" | "setItem" | "removeItem">

const DRAFTS_KEY = "offline_drafts"
const LEGACY_DRAFT_KEY = "offline_draft"

/** Unsaved drafts by day. Drafts stored in an older format are converted on the way. */
export function readDrafts(store?: KeyValueStore): Record<string, Draft> {
  try {
    const target = store ?? localStorage
    const { drafts, outdated } = parseQueue(target.getItem(DRAFTS_KEY))
    const legacy = target.getItem(LEGACY_DRAFT_KEY)
    if (legacy) {
      const today = localDay()
      const queued = drafts[today]
      drafts[today] = queued
        ? { ...queued, content: `${queued.content}<hr>${legacy}` }
        : { content: legacy, baseVersion: null, savedAt: Date.now() }
    }
    // The old copy goes only once the new one is stored.
    if ((legacy || outdated) && writeDrafts(target, drafts) && legacy) {
      target.removeItem(LEGACY_DRAFT_KEY)
    }
    return drafts
  } catch {
    return {}
  }
}

// Storing and removing work on the queue alone. Only readDrafts takes in the legacy
// draft, so that its text is always handed to a caller before its slot can change.
const readQueue = (store: KeyValueStore) => parseQueue(store.getItem(DRAFTS_KEY)).drafts

/** Returns false when the browser refuses to store the draft (full quota, private mode). */
export function putDraft(day: string, draft: Draft, store?: KeyValueStore): boolean {
  try {
    const target = store ?? localStorage
    const drafts = readQueue(target)
    if (writeDrafts(target, { ...drafts, [day]: draft })) return true
    // The text alone may still fit.
    const { content, baseVersion, savedAt } = draft
    return writeDrafts(target, { ...drafts, [day]: { content, baseVersion, savedAt } })
  } catch {
    return false
  }
}

/** With `content`, removes the draft only while it still holds that text. */
export function removeDraft(day: string, store?: KeyValueStore, content?: string): void {
  try {
    const target = store ?? localStorage
    const drafts = readQueue(target)
    if (content !== undefined && drafts[day]?.content !== content) return
    delete drafts[day]
    writeDrafts(target, drafts)
  } catch {
    // The draft stays stored, which loses nothing.
  }
}

/** One person's drafts, as a store for the functions above. Without an owner, the ones nobody has taken yet. */
export function draftsOf(owner: () => string | null, store?: KeyValueStore): KeyValueStore {
  const target = () => store ?? localStorage
  const keyFor = (key: string) => {
    const id = owner()
    if (id === null) return key
    // The single draft from before the queue belongs to nobody.
    return key === DRAFTS_KEY ? `${DRAFTS_KEY}:${id}` : null
  }
  const withKey = <T>(key: string, run: (key: string) => T, none: T) => {
    const own = keyFor(key)
    return own === null ? none : run(own)
  }
  return {
    getItem: (key) => withKey(key, (own) => target().getItem(own), null),
    setItem: (key, value) => withKey(key, (own) => target().setItem(own, value), undefined),
    removeItem: (key) => withKey(key, (own) => target().removeItem(own), undefined),
  }
}

/**
 * Gives the drafts without an owner to this person. They are taken once. What they were written on
 * may be someone else's entry, so only the text is taken, and it is added to the person's own day.
 */
export function adoptUnownedDrafts(userId: string, store?: KeyValueStore): void {
  try {
    const target = store ?? localStorage
    const unowned = readDrafts(target)
    if (Object.keys(unowned).length === 0) return
    const mine = draftsOf(() => userId, target)
    const drafts = readDrafts(mine)
    for (const [day, draft] of Object.entries(unowned)) {
      const own = drafts[day]
      drafts[day] = own
        ? { ...own, content: resolveConflict(own.content, draft.content).content }
        : { content: draft.content, baseVersion: null, savedAt: draft.savedAt }
    }
    if (!writeDrafts(mine, drafts)) return
    target.removeItem(DRAFTS_KEY)
    target.removeItem(LEGACY_DRAFT_KEY)
  } catch {
    // They stay where they are until the next time.
  }
}

/** `outdated` is true when a draft was stored as a bare HTML string. */
function parseQueue(raw: string | null): { drafts: Record<string, Draft>; outdated: boolean } {
  const drafts: Record<string, Draft> = {}
  let outdated = false
  let stored: unknown = null
  try {
    stored = JSON.parse(raw ?? "null")
  } catch {
    // An unreadable queue must not hide the draft stored beside it.
  }
  if (stored && typeof stored === "object" && !Array.isArray(stored)) {
    for (const [day, value] of Object.entries(stored)) {
      if (typeof value === "string") {
        drafts[day] = { content: value, baseVersion: null, savedAt: Date.now() }
        outdated = true
      } else if (typeof value?.content === "string") {
        drafts[day] = value as Draft
      }
    }
  }
  return { drafts, outdated }
}

function writeDrafts(store: KeyValueStore, drafts: Record<string, Draft>): boolean {
  try {
    if (Object.keys(drafts).length === 0) store.removeItem(DRAFTS_KEY)
    else store.setItem(DRAFTS_KEY, JSON.stringify(drafts))
    return true
  } catch {
    return false
  }
}
