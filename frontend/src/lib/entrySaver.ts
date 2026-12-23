import { resolveConflict } from "./conflict"
import { putDraft, readDrafts, removeDraft, type Draft, type KeyValueStore } from "./drafts"
import { saveEntry, type SaveResult } from "./saveEntry"

export type SaverEvent =
  | { status: "saving" }
  | { status: "saved"; id: string; version: number; at: number }
  | { status: "conflict"; content: string; kind: "mine" | "theirs" | "both" }
  | { status: "unauthorized"; stored: boolean }
  | { status: "failed"; stored: boolean }

export type EntrySaver = ReturnType<typeof createEntrySaver>

// Another device that keeps saving must not hold this page in a loop.
const MAX_CONFLICTS = 3
const MAX_KNOWN_TEXTS = 100

/** The text to open a day with, given the draft this device kept for it. */
export function openingText(
  draft: Draft | undefined,
  server: { content: string; version: number },
): { content: string; restored: boolean } {
  if (!draft || draft.content === server.content) return { content: server.content, restored: false }
  // Written on top of the version the server still has, so it is simply newer.
  if (draft.baseVersion === server.version) return { content: draft.content, restored: true }
  const { content, kind } = resolveConflict(draft.content, server.content)
  return { content, restored: kind === "mine" || kind === "both" }
}

/**
 * Saves the open day, one request at a time, and keeps its text on the device when that fails.
 *
 * Create it while the page shows the server's text: that text counts as saved. A `conflict`
 * event carries the text the page must show, and the page must show it before the handler
 * returns, because the saver then saves whatever the page holds.
 */
export function createEntrySaver(opts: {
  day: string
  version: number
  /** A stored draft whose text is about to be put on the page. */
  draft?: string
  getContent: () => string
  onEvent: (event: SaverEvent) => void
  save?: (input: { content: string; day: string; baseVersion: number | null }) => Promise<SaveResult>
  store?: KeyValueStore
  now?: () => number
}) {
  const { day, getContent, onEvent, save = saveEntry, store, now = Date.now } = opts
  let version = opts.version
  let savedText = getContent()
  let storedText = opts.draft
  let refusedText: string | null = null
  let lastFailed = false
  let running: Promise<SaveResult> | null = null
  let queued: Promise<SaveResult> | null = null

  // Texts the page's text grew from. When the server holds one of them, nobody else wrote
  // anything: most often it is our own save whose reply was lost.
  let known = new Set([savedText])
  if (opts.draft !== undefined) known.add(opts.draft)

  function stash(): boolean {
    const content = getContent()
    const stored = putDraft(day, { content, baseVersion: version, savedAt: now() }, store)
    if (stored) storedText = content
    return stored
  }

  /** Removes the draft, unless another page stored a different text for this day. */
  function forgetDraft() {
    const content = readDrafts(store)[day]?.content
    if (content !== undefined && (content === savedText || content === storedText)) removeDraft(day, store)
  }

  async function run(): Promise<SaveResult> {
    lastFailed = false
    onEvent({ status: "saving" })
    for (let conflicts = 0; ; ) {
      const sent = getContent()
      // The earliest attempts are kept: they are the likeliest to have reached the server.
      if (known.size < MAX_KNOWN_TEXTS) known.add(sent)
      const result = await save({ content: sent, day, baseVersion: version })

      if (result.status === "saved") {
        version = result.version
        savedText = sent
        refusedText = null
        known = new Set([sent])
        if (getContent() === sent) forgetDraft()
        onEvent({ status: "saved", id: result.id, version, at: now() })
        return result
      }

      if (result.status === "conflict") {
        version = result.version
        const isOurs = result.content === sent || result.content === storedText || known.has(result.content)
        if (!isOurs) {
          const { content, kind } = resolveConflict(getContent(), result.content)
          if (kind !== "same") onEvent({ status: "conflict", content, kind })
        }
        known.add(result.content)
        if (++conflicts < MAX_CONFLICTS) continue
      }

      lastFailed = true
      if (result.status === "failed" && result.reason === "http_422") refusedText = sent
      onEvent({ status: result.status === "unauthorized" ? "unauthorized" : "failed", stored: stash() })
      return result
    }
  }

  function start() {
    running = run().finally(() => {
      running = null
    })
    return running
  }

  return {
    /** Saves the current text. While a save is running, waits for it and then saves the latest text once. */
    flush(): Promise<SaveResult> {
      if (queued) return queued
      if (!running) return start()
      const next = () => {
        queued = null
        return start()
      }
      queued = running.then(next, next)
      return queued
    },
    /** Writes the current text to the drafts at once, without the network. */
    stash,
    isDirty: () => getContent() !== savedText,
    /** True when the last save failed and trying again could help. */
    needsRetry: () => lastFailed && getContent() !== refusedText,
    version: () => version,
    /** Takes the page's current text as what the server holds at this version. */
    setVersion(v: number) {
      version = v
      savedText = getContent()
      known = new Set([savedText])
      lastFailed = false
    },
  }
}
