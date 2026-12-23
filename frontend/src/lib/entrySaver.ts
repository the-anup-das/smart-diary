import { includesText, resolveConflict } from "./conflict"
import { putDraft, readDrafts, removeDraft, type Draft, type KeyValueStore } from "./drafts"
import { saveEntry, type SaveResult } from "./saveEntry"

/** What a page shows about saving. `stored` is false when the browser refused to keep the text. */
export type SaveState =
  | { status: "saving" }
  | { status: "saved"; id: string; version: number; at: number }
  | { status: "unauthorized"; stored: boolean }
  /** `tooLong`: the server will never take this text, so there is no use in trying again. */
  | { status: "failed"; stored: boolean; tooLong?: true }

export type SaverEvent =
  | SaveState
  /** The page shows the day. `merged`: another version was added while no page was open. */
  | { status: "opened"; id: string | null; loaded: boolean; restored: boolean; merged: boolean }
  /** The page now also shows another version (`both`), or only that one, which had all of ours (`theirs`). */
  | { status: "conflict"; kind: "theirs" | "both" }
  /** Someone else has signed in and the text is stored for its writer: the page has to go. */
  | { status: "replaced" }
  /** The server is older than the page, so nothing is sent to it. */
  | { status: "outdated" }

/** An open editor. The saver reads its text and changes it when another version has to be added. */
export type Page = {
  getContent: () => string
  showText: (html: string) => void
  onEvent: (event: SaverEvent) => void
}

/** `version` is null when the server does not know versions. */
export type ServerEntry = { id: string | null; version: number | null; content: string }
export type EntrySaver = ReturnType<typeof createEntrySaver>

const SAVE_DELAY_MS = 1500
// Another device that keeps saving must not hold this page in a loop.
const MAX_CONFLICTS = 3
const MAX_UNANSWERED = 100
const MAX_PENDING = 5
// Sending the same text again would not help.
const REFUSED = new Set(["too_long", "http_422"])

/** The latest of our earlier texts that another version includes, so nothing in it has to be added again. */
const lastCommon = (earlier: string[], theirs: string) => earlier.findLast((sent) => includesText(theirs, sent))

/** True when the draft was written on a newer version than this answer, which was slow to arrive. */
const isAhead = (draft: Draft, server: { version: number | null }) =>
  server.version !== null && (draft.baseVersion ?? 0) > server.version

/** The text to open a day with, given the draft this device kept for it. */
export function openingText(
  draft: Draft | undefined,
  server: { content: string; version: number | null },
): { content: string; restored: boolean } {
  if (!draft || draft.content === server.content) return { content: server.content, restored: false }
  if (isAhead(draft, server)) return { content: draft.content, restored: true }
  // The server holds the text the draft was written on, or one sent on the way to it, so the draft is simply newer.
  // The version alone says so only when that text is not known: a server from before versions does not raise it.
  const isNewer =
    (draft.base === undefined && draft.baseVersion !== null && draft.baseVersion === server.version) ||
    draft.base === server.content ||
    draft.pending?.includes(server.content)
  if (isNewer) return { content: draft.content, restored: true }
  const common = lastCommon(draft.pending ?? [], server.content) ?? draft.base
  const { content, kind } = resolveConflict(draft.content, server.content, common)
  return { content, restored: kind === "mine" || kind === "both" }
}

/**
 * Saves one day, one request at a time, and keeps its text on the device when that fails.
 *
 * It outlives the pages that show the day: when a page leaves, the saver takes its last text
 * and goes on, and the next page for the day gets that text back.
 */
export function createEntrySaver(opts: {
  day: string
  save?: (input: { content: string; day: string; baseVersion: number | null }) => Promise<SaveResult>
  store?: KeyValueStore
  now?: () => number
  /** Runs before each save, for as long as it returns a promise. */
  prepare?: () => Promise<unknown> | undefined
  /** Called when the state changed while no save is running. */
  onSettled?: () => void
}) {
  const { day, save = saveEntry, store, now = Date.now, prepare, onSettled } = opts
  let page: Page | null = null
  // The day's text while no page shows it.
  let text = ""
  let entryId: string | null = null
  // The version our text was written on, and the text the server had at that version.
  let version = 0
  let baseText: string | undefined
  // The saved text as the page writes it; null when it was never on a page.
  let savedText: string | null = null
  let loaded = false
  let fromDraft = false
  let mergedAway = false

  // Texts of ours that may have reached the server without an answer. When the server holds
  // one of them, nobody else wrote anything.
  let unanswered: string[] = []
  let sending: string | null = null
  let storedText: string | null = null
  let stored = true
  // Another tab's draft for this day that is not in our text yet. While it is set, what is
  // stored here holds both texts.
  let otherDraft: Draft | null = null

  let state: SaveState | null = null
  let refusedText: string | null = null
  let lastFailed = false
  let timer: ReturnType<typeof setTimeout> | undefined
  let running: Promise<SaveResult> | null = null
  let queued: { result: Promise<SaveResult>; quiet: boolean } | null = null

  const current = () => (page ? page.getContent() : text)
  const isDirty = () => current() !== savedText
  const isOurs = (content: string) =>
    content === baseText || content === savedText || content === current() || unanswered.includes(content)

  function show(content: string) {
    if (page) page.showText(content)
    else text = content
  }

  function emit(event: SaveState) {
    if (event.status !== "saving") state = event
    page?.onEvent(event)
  }

  function mayHaveArrived(content: string) {
    // The earliest are kept: they are the likeliest to have reached the server.
    if (unanswered.length < MAX_UNANSWERED && !unanswered.includes(content)) unanswered.push(content)
  }

  /** A text that both our text and the draft were written on, when one is known. */
  function commonWith(draft: Draft): string | undefined {
    if (draft.base === baseText) return baseText
    if (draft.base !== undefined && includesText(current(), draft.base)) return draft.base
    return baseText !== undefined && includesText(draft.content, baseText) ? baseText : undefined
  }

  function findOtherDraft() {
    const draft = readDrafts(store)[day]
    if (draft && draft.content !== storedText && !isOurs(draft.content)) otherDraft = draft
  }

  /** Writes the text to the drafts at once, without the network. */
  function stash(): boolean {
    findOtherDraft()
    const ours = current()
    const content = otherDraft ? resolveConflict(ours, otherDraft.content, commonWith(otherDraft)).content : ours
    const pending = [...new Set([sending, unanswered.at(-1), ...unanswered, ...(otherDraft?.pending ?? [])])]
      .filter((sent): sent is string => typeof sent === "string" && sent !== content && sent !== baseText)
      .slice(0, MAX_PENDING)
    stored = putDraft(day, { content, baseVersion: version, savedAt: now(), base: baseText, pending }, store)
    if (stored) {
      storedText = content
      // Another tab may send it from there.
      if (!otherDraft) mayHaveArrived(content)
    }
    return stored
  }

  /** Adds another version of the day to our text. */
  function merge(theirs: string, common: string | undefined) {
    const { content, kind } = resolveConflict(current(), theirs, common)
    if (kind !== "theirs" && kind !== "both") return
    show(content)
    if (page) page.onEvent({ status: "conflict", kind })
    else if (kind === "both") mergedAway = true
  }

  /** Stores the text after a failed save, once it also holds what another tab left. */
  function keep(): boolean {
    findOtherDraft()
    if (otherDraft) {
      merge(otherDraft.content, commonWith(otherDraft))
      mayHaveArrived(otherDraft.content)
      otherDraft = null
    }
    return stash()
  }

  /** Removes the draft stored here, and puts back another tab's text it was stored with. */
  function forgetDraft() {
    const content = readDrafts(store)[day]?.content
    if (content === undefined || (content !== savedText && content !== storedText)) return
    if (otherDraft) {
      putDraft(day, otherDraft, store)
      // It held the other text too, which is no longer accounted for here.
      storedText = null
    } else {
      removeDraft(day, store)
    }
    otherDraft = null
  }

  function takeDraft(draft: Draft) {
    version = draft.baseVersion ?? 0
    baseText = draft.base
    for (const sent of [...(draft.pending ?? []), draft.content]) mayHaveArrived(sent)
    storedText = draft.content
    stored = true
  }

  /** Goes on with the draft another tab put in place of ours, if it was written on from our text or has all of it. */
  function followStoredDraft() {
    if (page || otherDraft || text !== storedText) return
    const draft = readDrafts(store)[day]
    if (!draft || draft.content === storedText) return
    if (!draft.pending?.includes(text) && !includesText(draft.content, text)) return
    takeDraft(draft)
    text = draft.content
  }

  async function run(quiet: boolean): Promise<SaveResult> {
    lastFailed = false
    followStoredDraft()
    if (!quiet) emit({ status: "saving" })
    const preparing = prepare?.()
    if (preparing) await preparing
    for (let conflicts = 0; ; ) {
      const sent = current()
      sending = sent
      // Before the answer, so that a text stored meanwhile counts as the later one.
      mayHaveArrived(sent)
      const result = await save({ content: sent, day, baseVersion: version })
      sending = null

      if (result.status === "saved") {
        loaded = true
        entryId = result.id
        version = result.version
        savedText = baseText = sent
        refusedText = null
        unanswered = []
        if (current() === sent) forgetDraft()
        emit({ status: "saved", id: result.id, version, at: now() })
        return result
      }

      if (result.status === "conflict") {
        loaded = true
        entryId = result.id
        version = result.version
        const theirs = result.content
        if (theirs === storedText && otherDraft) {
          // Our own draft, saved by another tab: only the other text in it is new here.
          merge(otherDraft.content, commonWith(otherDraft))
          otherDraft = null
        } else if (theirs !== storedText && !isOurs(theirs)) {
          merge(theirs, lastCommon(unanswered, theirs) ?? baseText)
        }
        baseText = theirs
        // The version has moved on, so nothing sent before can still be carried out.
        unanswered = []
        if (++conflicts < MAX_CONFLICTS) continue
      }

      lastFailed = true
      if (result.status === "failed" && REFUSED.has(result.reason)) refusedText = sent
      const stored = keep()
      if (result.status === "unauthorized") emit({ status: "unauthorized", stored })
      else if (result.status === "failed" && result.reason === "too_long") emit({ status: "failed", stored, tooLong: true })
      else emit({ status: "failed", stored })
      return result
    }
  }

  function start(quiet: boolean) {
    running = run(quiet).finally(() => {
      running = null
      if (!queued) onSettled?.()
    })
    return running
  }

  /**
   * Saves the current text. While a save is running, waits for it and then saves the latest text once.
   * A quiet save tells the page only how it ended.
   */
  function flush({ quiet = false } = {}): Promise<SaveResult> {
    clearTimeout(timer)
    if (queued) {
      queued.quiet &&= quiet
      return queued.result
    }
    if (!running) return start(quiet)
    const next = () => {
      const { quiet } = queued!
      queued = null
      return start(quiet)
    }
    queued = { quiet, result: running.then(next, next) }
    return queued.result
  }

  return {
    /** Shows a day without a saver on a page: the server's text, or null when it could not be loaded, and any draft. */
    open(newPage: Page, server: ServerEntry | null, merged = false) {
      page = newPage
      const draft = readDrafts(store)[day]
      let restored = false
      if (server) {
        // Without a version, the day is loaded again until it has one.
        loaded = server.version !== null
        page.showText(server.content)
        const opening = openingText(draft, server)
        restored = opening.restored
        if (draft && restored) {
          takeDraft(draft)
          savedText = page.getContent()
          page.showText(opening.content)
        } else {
          savedText = page.getContent()
          if (draft) removeDraft(day, store, draft.content)
        }
        entryId = server.id
        if (!draft || !isAhead(draft, server)) {
          // Sent on an older version, so it can no longer be carried out.
          if (server.version !== null && draft?.baseVersion !== server.version) unanswered = []
          version = server.version ?? 0
          baseText = server.content
        }
      } else {
        savedText = page.getContent()
        if (draft) {
          takeDraft(draft)
          page.showText(draft.content)
        }
      }
      page.onEvent({ status: "opened", id: entryId, loaded, restored, merged })
      if (isDirty()) void flush()
    },

    /** Takes a stored draft whose day no page shows. */
    resume(draft: Draft) {
      takeDraft(draft)
      text = draft.content
      fromDraft = true
    },

    /** Shows the day on a new page, with the text as it is here. */
    attach(newPage: Page) {
      text = current()
      const wasDirty = isDirty()
      page = newPage
      page.showText(text)
      // The page may write the same text differently.
      if (!wasDirty) savedText = page.getContent()
      page.onEvent({
        status: "opened", id: entryId, loaded: loaded || state?.status !== "failed",
        restored: fromDraft && wasDirty, merged: mergedAway,
      })
      fromDraft = mergedAway = false
      if (running) page.onEvent({ status: "saving" })
      else if (state) page.onEvent(state)
      if (wasDirty && !running) void flush()
    },

    /** Takes the page's last text and goes on without it. */
    detach(oldPage: Page) {
      if (page !== oldPage) return
      text = page.getContent()
      page = null
      clearTimeout(timer)
      if (isDirty()) {
        stash()
        void flush()
      }
      onSettled?.()
    },

    /** The page's text changed: saves it after a short pause in the writing. */
    changed() {
      clearTimeout(timer)
      timer = setTimeout(() => void flush(), SAVE_DELAY_MS)
    },

    flush,
    stash,
    isDirty,
    isAttached: () => page !== null,
    /** True while the text as it is now is on its way. */
    isSending: () => sending === current(),
    /** True when nothing is left to do and no page shows the day. */
    isDone: () => !page && !running && !queued && !isDirty(),
    /** True for text that exists only here: not saved, and the browser refused to store it. */
    isUnstored: () => !stored && isDirty(),
    wasMergedAway: () => mergedAway,
    /** True when trying again could help. */
    needsRetry: () => !running && isDirty() && (lastFailed || !page) && current() !== refusedText,
    /** True for an untouched page whose day could not be loaded. */
    needsLoad: () => page !== null && !loaded && !running && !lastFailed && !isDirty(),
    version: () => version,
    /** True when this is the server's text as last seen. */
    isServerText: (content: string) => content === baseText,

    /** The day turned out to be another person's: their server text is not what ours was written on. */
    forgetServer() {
      if (!isDirty()) return
      version = 0
      baseText = undefined
      savedText = null
      unanswered = []
    },

    /** The entry was deleted: the page's current text is what is left of the day. */
    deleted() {
      clearTimeout(timer)
      entryId = null
      version = 0
      baseText = ""
      savedText = current()
      unanswered = []
      lastFailed = false
      state = null
      forgetDraft()
    },
  }
}
