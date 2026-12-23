import { resolveConflict } from "./conflict"
import { putDraft, readDrafts, removeDraft, type KeyValueStore } from "./drafts"
import { saveEntry, type SaveResult } from "./saveEntry"

/** Returns a function that saves every stored draft except the open day's, one round at a time. */
export function createDraftRetry(
  opts: {
    save?: (input: { content: string; day: string; baseVersion: number | null }) => Promise<SaveResult>
    store?: KeyValueStore
  } = {},
): (openDay: string) => Promise<void> {
  const { save = saveEntry, store } = opts
  // Texts the server will never accept, by day.
  const refused = new Map<string, string>()
  let running: Promise<void> | null = null

  const isStored = (day: string, content: string) => readDrafts(store)[day]?.content === content

  async function retryDay(day: string, content: string, baseVersion: number) {
    let result = await save({ content, day, baseVersion })
    let storedText = content

    if (result.status === "conflict") {
      const merged = resolveConflict(content, result.content)
      if (merged.kind === "same" || merged.kind === "theirs") {
        if (isStored(day, content)) removeDraft(day, store)
        return
      }
      // Another page changed the draft meanwhile, so the next round starts from that text.
      if (!isStored(day, content)) return
      // Stored first: if this save fails too, the next round must not combine the texts again.
      const { version } = result
      content = merged.content
      if (putDraft(day, { content, baseVersion: version, savedAt: Date.now() }, store)) storedText = content
      result = await save({ content, day, baseVersion: version })
    }

    if (result.status === "saved" && isStored(day, storedText)) removeDraft(day, store)
    if (result.status === "failed" && result.reason === "http_422") refused.set(day, storedText)
  }

  async function round(openDay: string) {
    for (const [day, draft] of Object.entries(readDrafts(store))) {
      if (day === openDay || refused.get(day) === draft.content) continue
      // Without a known version, 0 makes the server answer with its own text instead of replacing it.
      await retryDay(day, draft.content, draft.baseVersion ?? 0)
    }
  }

  return (openDay) => {
    running ??= round(openDay).finally(() => {
      running = null
    })
    return running
  }
}

/** One retrier for the whole app, so two pages in a row never save the same draft at once. */
export const retryStoredDrafts = createDraftRetry()
