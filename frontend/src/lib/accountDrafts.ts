import { draftsOf, type KeyValueStore } from "./drafts"

/** Removes a person's unsaved drafts from this browser, just before a page of theirs is left for good. */
export function eraseDrafts(
  userId: string,
  env: { store?: KeyValueStore; page?: EventTarget; document?: EventTarget } = {},
): void {
  const { store, page = window, document: doc = document } = env
  const erase = () => {
    try {
      draftsOf(() => userId, store).removeItem("offline_drafts")
    } catch {
      // The browser refuses access to its storage.
    }
  }
  erase()
  // A day with unsaved text is stored once more as the window leaves. These listeners run after that.
  page.addEventListener("pagehide", erase)
  doc.addEventListener("visibilitychange", erase)
}
