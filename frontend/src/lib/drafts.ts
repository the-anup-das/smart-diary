import { localDay } from "./day"

export type Draft = { content: string; baseVersion: number | null; savedAt: number }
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
    return writeDrafts(target, { ...readQueue(target), [day]: draft })
  } catch {
    return false
  }
}

export function removeDraft(day: string, store?: KeyValueStore): void {
  try {
    const target = store ?? localStorage
    const drafts = readQueue(target)
    delete drafts[day]
    writeDrafts(target, drafts)
  } catch {
    // The draft stays stored, which loses nothing.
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
