import { eraseDrafts } from "./accountDrafts"
import { deletedIn, deletedUser, forgetHere, identifyUser, isSignedOut, rememberedUser, SIGNED_OUT_KEY, USER_KEY, type Identity, type Person } from "./currentUser"
import { adoptUnownedDrafts, draftsOf, readDrafts, type KeyValueStore } from "./drafts"
import { createEntrySaver, type EntrySaver, type Page, type ServerEntry } from "./entrySaver"
import { loadEntry, type LoadResult } from "./loadEntry"
import { saveEntry, type SaveInput, type SaveResult } from "./saveEntry"

const RETRY_EVERY_MS = 20_000
// How soon an open page notices that its session was ended from another device.
const ASK_EVERY_MS = 60_000
const SEND_BEFORE_UPDATE_MS = 3000

/** Unsaved text of days other than the page's own. `unstored`: some of it exists only in this window. */
export type OtherDays = { count: number; unstored: boolean }

export type DayPage = Page & { onOtherDays: (days: OtherDays) => void }

export type OpenDay = {
  /** Null until the day is on the page. */
  saver: () => EntrySaver | null
  close: () => void
}

/** `diary`: every page behind the sign-in. `nothing`: until the server has said who is signed in. */
export type Shown = "diary" | "nothing" | "signIn"

/** The part of the window that shows the pages behind the sign-in. */
export type SignedInPage = {
  /** Nothing can be read until `uncover`. */
  cover: () => void
  uncover: () => void
  /** Takes away what is there, at once, and starts with this instead, uncovered. The window itself stays. */
  show: (what: Shown, person: Person) => void
  /** Loads the sign-in page in place of the window, which ends everything in it. */
  load: () => void
}

type View = { day: string; page: DayPage; entry: Entry | null }
type Entry = {
  owner: string | null
  day: string
  saver: EntrySaver
  /** The number of doubts about the server when its text for this day was last known here. */
  comparedAt: number | null
  /** True while the page is being left, which it may not survive. */
  leaving: boolean
  /** Ends the comparison before a save, and sends the text without it. */
  stopComparing: (() => void) | null
}

/**
 * Every day with unsaved text has one saver here, whether a page shows it or not, so a day is
 * never saved along two paths. A saver works only while the person it was made for is signed in.
 */
export function createSavers(opts: {
  save?: (input: SaveInput) => Promise<SaveResult>
  load?: (day: string) => Promise<LoadResult>
  identify?: () => Promise<Identity>
  remembered?: () => string | null
  signedOut?: () => boolean
  store?: KeyValueStore
} = {}) {
  const { save = saveEntry, store } = opts
  const remembered = opts.remembered ?? (() => rememberedUser(store))
  const nobodyIsSignedIn = opts.signedOut ?? (() => isSignedOut(store))
  const askServer = opts.identify ?? (() => identifyUser(undefined, store))

  let entries: Entry[] = []
  const pages = new Set<View>()
  // Days that got another version added while closed, until the writer sees them.
  const mergedAway: { owner: string | null; day: string }[] = []
  let identifying: Promise<string | null> | null = null
  let running: Promise<void> | null = null
  let started = false
  // A server from before entries had versions changes a day without raising its version. So a day is
  // compared with the server before it is first sent, and again after anything that could mean that
  // the server was replaced meanwhile.
  let doubts = 0
  let outdated = false
  let signedOut = false
  // What this window shows of the pages behind the sign-in, and whose they are. Null on other pages.
  let shown: { person: Person; ownerLeft: boolean; page: SignedInPage; what: Shown; loading: boolean } | null = null
  // Accounts this window has heard were deleted. The mark of that is gone once somebody signs in.
  const deletedAccounts = new Set<string>()
  // What waits until no text exists only in this window.
  let waiting: (() => void)[] = []

  /** Loads a day for `owner`. If somebody else has signed in meanwhile, that is no day of theirs. */
  async function load(day: string, owner: string | null): Promise<LoadResult> {
    let result = await (opts.load ?? loadEntry)(day)
    if ("owner" in result && result.owner !== undefined && owner !== null && result.owner !== owner) result = { status: "unauthorized" }
    if (result.status !== "failed") signedOut = result.status === "unauthorized"
    if (result.status === "loaded") outdated = false
    else if (result.status === "outdated") tellOutdated()
    else if (result.status === "failed") doubts++
    return result
  }

  function tellOutdated() {
    doubts++
    if (outdated) return
    outdated = true
    for (const { page, entry } of pages) if (entry) page.onEvent({ status: "outdated" })
  }

  function storedUser(): string | null {
    try {
      return (store ?? localStorage).getItem(USER_KEY)
    } catch {
      return remembered()
    }
  }

  const asEntry = (result: LoadResult): ServerEntry | null =>
    result.status === "loaded" ? result : result.status === "outdated" ? { ...result, version: null } : null

  /** A person's drafts. Those of a deleted account are not stored again, by a page that did not know yet. */
  function storeOf(owner: () => string | null): KeyValueStore {
    const drafts = draftsOf(owner, store)
    return {
      ...drafts,
      setItem: (key, value) => {
        const person = owner()
        if (person === null || (person !== deletedUser(store) && !deletedAccounts.has(person))) drafts.setItem(key, value)
      },
    }
  }

  const find = (owner: string | null, day: string) => entries.find((e) => e.owner === owner && e.day === day)

  function add(owner: string | null, day: string): Entry {
    const entry: Entry = {
      owner,
      day,
      comparedAt: null,
      leaving: false,
      stopComparing: null,
      saver: createEntrySaver({
        day,
        store: storeOf(() => entry.owner),
        // A version belongs to one person's entry, so nothing is sent before it is known whose it is.
        prepare: () => (entry.owner === null ? identify() : undefined),
        save: async (input) => {
          if (entry.owner === null) return { status: "failed", reason: "unknown_user" }
          if (entry.owner !== remembered()) return { status: "unauthorized" }
          let { baseVersion } = input
          const now = doubts
          // A page that is being left has no time for two requests, and an older server refuses this one.
          const mayGoAtOnce = () => entry.comparedAt !== null && !outdated && !signedOut
          let leaving = entry.leaving
          if (entry.comparedAt !== now && !(leaving && mayGoAtOnce())) {
            const left = new Promise<null>((done) => (entry.stopComparing = () => mayGoAtOnce() && done(null)))
            const answer = await Promise.race([load(entry.day, entry.owner), left])
            entry.stopComparing = null
            if (answer === null) leaving = true
            else {
              const { status } = answer
              if (status === "unauthorized") void identify()
              if (status === "outdated") return { status: "failed", reason: "outdated_server" }
              if (status !== "loaded") return status === "failed" ? { status, reason: "network" } : { status }
              entry.comparedAt = now
              if (!entry.saver.isServerText(answer.content)) {
                // No entry has version 0, so the server answers with its text and refuses if someone else has signed in.
                // The loaded text is not used, because it may be theirs. Until that answer, the day counts as not compared.
                baseVersion = 0
                entry.comparedAt = null
              }
            }
          }
          const result = await save({ ...input, baseVersion, userId: entry.owner, leaving })
          if (result.status !== "failed") signedOut = result.status === "unauthorized"
          if (result.status === "saved" || result.status === "conflict") entry.comparedAt = now
          if (result.status === "failed") {
            if (result.reason === "outdated_server") tellOutdated()
            else doubts++
          }
          // The session ended, or someone else has signed in.
          if (result.status === "unauthorized") {
            doubts++
            void identify()
          }
          return result
        },
        onSettled: () => settle(entry),
      }),
    }
    entries.push(entry)
    return entry
  }

  function settle(entry: Entry) {
    const { saver } = entry
    // Someone else's text waits in their drafts.
    const handedOver = () => entry.owner !== remembered() && !saver.isAttached() && saver.isDirty() && saver.stash()
    if (entries.includes(entry) && (saver.isDone() || handedOver())) {
      entries = entries.filter((e) => e !== entry)
      if (saver.wasMergedAway()) mergedAway.push({ owner: entry.owner, day: entry.day })
    }
    tellPages()
    goOn()
  }

  function otherDays(day: string): OtherDays {
    const owner = remembered()
    const waiting = entries.filter((e) => !e.saver.isAttached() && e.saver.isDirty())
    const days = new Set([
      ...Object.keys(readDrafts(draftsOf(() => owner, store))),
      ...waiting.filter((e) => e.owner === owner).map((e) => e.day),
    ])
    days.delete(day)
    return { count: days.size, unstored: waiting.some((e) => e.saver.isUnstored()) }
  }

  function tellPages() {
    for (const { day, page } of pages) page.onOtherDays(otherDays(day))
  }

  /** Stores all unsaved text. False while some of it exists only in this window. */
  function storeAll(): boolean {
    for (const { saver } of entries) if (saver.isDirty()) saver.stash()
    return !entries.some((e) => e.saver.isUnstored())
  }

  /**
   * Decides what this window may show, from who is signed in as far as is known. It is asked anew each time that
   * may have changed. A person's pages go as soon as they are not the one: with the window, or within it while
   * it holds the only copy of some text. `answered`: the server has just said that nobody is signed in.
   */
  function decide({ answered = false } = {}) {
    if (!shown) return
    // The window is being loaded again, unless text turned up meanwhile that exists only here.
    if (shown.loading && storeAll()) return
    if (shown.loading) Object.assign(shown, { loading: false, what: "nothing" })
    const user = remembered()
    if (user === null && !shown.ownerLeft && !nobodyIsSignedIn()) return // not known
    shown.person.id ??= user
    if (user !== null && user === shown.person.id) {
      if (shown.what !== "diary") show("diary")
    } else if (storeAll()) {
      shown.loading = true
      shown.page.load()
    } else if (user !== null) {
      shown.person = { id: user }
      show("diary")
    } else {
      const next = answered || shown.what === "signIn" ? "signIn" : "nothing"
      if (shown.what !== next) show(next)
    }
  }

  function show(what: Shown) {
    shown!.what = what
    shown!.page.show(what, shown!.person)
  }

  /** Somebody signed in or out, here or in another tab. `deleted`: whose account no longer exists. */
  function personChanged(id: string | null, deleted: string | null = null) {
    if (id === null) {
      forgetHere()
      deleted ??= deletedUser(store)
      if (deleted !== null) {
        deletedAccounts.add(deleted)
        entries = entries.filter((e) => e.owner !== deleted)
        eraseDrafts(deleted, { store })
      }
    }
    if (shown) shown.ownerLeft = id === null
    decide()
    // A question from before this change does not count, so it is asked again after that.
    if (shown?.what === "nothing") void Promise.resolve(identifying).then(() => identify())
  }

  /** Asks the server whether this is still the page of the person who is signed in. */
  function checkPage({ covered }: { covered: boolean }) {
    const own = shown
    if (!own) return
    if (covered) own.page.cover()
    void identify().then(() => {
      if (covered && !own.loading && own === shown) own.page.uncover()
    })
  }

  /** Does what waited for the window to hold no only copy, now that it may hold none. */
  function goOn() {
    if (waiting.length === 0 || !storeAll()) return
    const all = waiting
    waiting = []
    for (const go of all) go()
  }

  /** Finds out who is signed in, and gives them what was written before anybody was known. */
  function identify(): Promise<string | null> {
    identifying ??= askServer()
      .then(({ user: owner, answered }) => {
        if (owner !== null) {
          for (const entry of entries) {
            if (entry.owner !== null || find(owner, entry.day)) continue
            entry.owner = owner
            entry.saver.forgetServer()
          }
          adoptUnownedDrafts(owner, store)
        }
        if (shown) shown.ownerLeft = owner === null && nobodyIsSignedIn()
        decide({ answered })
        return owner
      })
      .finally(() => {
        identifying = null
      })
    return identifying
  }

  function hasWork() {
    const owner = remembered()
    return (
      entries.some((e) => e.owner !== owner || e.saver.needsRetry() || e.saver.needsLoad()) ||
      Object.keys(readDrafts(draftsOf(() => owner, store))).some((day) => !find(owner, day)) ||
      Object.keys(readDrafts(store)).length > 0
    )
  }

  async function round() {
    if (!hasWork()) return
    const owner = await identify()
    const work = entries.map(async (entry) => {
      const { saver } = entry
      if (entry.owner !== owner) {
        settle(entry)
      } else if (saver.needsLoad()) {
        if (owner === null) return
        const now = doubts
        const answer = asEntry(await load(entry.day, entry.owner))
        const open = [...pages].find((p) => p.entry === entry)
        if (!answer || !open || !saver.needsLoad()) return
        if (answer.version !== null) {
          entry.comparedAt = now
          saver.open(open.page, answer)
        } else if (!saver.isServerText(answer.content)) {
          saver.open(open.page, answer)
          open.page.onEvent({ status: "outdated" })
        }
      } else if (saver.needsRetry()) {
        await saver.flush({ quiet: true })
      }
    })
    for (const [day, draft] of Object.entries(readDrafts(draftsOf(() => owner, store)))) {
      // A page that is being opened takes the draft itself.
      if (find(owner, day) || [...pages].some((p) => p.day === day && !p.entry)) continue
      const { saver } = add(owner, day)
      saver.resume(draft)
      work.push(saver.flush({ quiet: true }).then(() => {}))
    }
    await Promise.all(work)
    tellPages()
    goOn()
  }

  /** Tries everything unsaved again. One round at a time. */
  function retry(): Promise<void> {
    running ??= round().finally(() => {
      running = null
    })
    return running
  }

  function hasUnsaved() {
    const owner = remembered()
    return (
      entries.some((e) => (e.owner === null || e.owner === owner) && e.saver.isDirty()) ||
      Object.keys({ ...readDrafts(store), ...readDrafts(draftsOf(() => owner, store)) }).length > 0
    )
  }

  /** Sends everything unsaved, for at most `limit` ms. Returns whether some of it is still unsaved. */
  async function sendAll(limit: number): Promise<boolean> {
    const owner = remembered()
    const mine = entries.filter((e) => e.owner === owner && e.saver.isDirty())
    let timer: ReturnType<typeof setTimeout> | undefined
    await Promise.race([
      // `retry` takes the drafts without a saver, but does not wait for a save that is already running.
      Promise.all([...mine.map((e) => e.saver.flush({ quiet: true })), retry()]),
      new Promise((done) => (timer = setTimeout(done, limit))),
    ])
    clearTimeout(timer)
    return hasUnsaved()
  }

  /** Runs `send`, which stores and saves the day's text, without anything that could hold the save back. */
  function sendAtOnce(entry: Entry, send: () => void) {
    entry.leaving = true
    send()
    entry.leaving = false
    entry.stopComparing?.()
  }

  /** Stores and sends unsaved text before the window can go away. */
  function leave() {
    for (const entry of entries) {
      const { saver } = entry
      if (!saver.isDirty()) continue
      sendAtOnce(entry, () => {
        saver.stash()
        // Browsers say twice that a page is left: when it is hidden and when it goes.
        if (!saver.isSending()) void saver.flush({ quiet: true })
      })
    }
  }

  return {
    /** Puts a day on a page. The page can be written on once it gets the `opened` event. */
    open(day: string, page: DayPage): OpenDay {
      const view: View = { day, page, entry: null }
      let closed = false
      pages.add(view)

      const attach = (entry: Entry) => {
        view.entry = entry
        entry.saver.attach(page)
        if (outdated) page.onEvent({ status: "outdated" })
        tellPages()
      }
      const show = async (): Promise<void> => {
        const before = remembered()
        const now = doubts
        const [owner, answer] = await Promise.all([identify(), load(day, null)])
        // The day may have been loaded for the person who was signed in before.
        const isOwn = "owner" in answer && answer.owner !== undefined ? answer.owner === owner : before === null || before === owner
        const result = isOwn ? answer : await load(day, owner)
        if (closed) return
        // Someone else signed in during the load, in this window or in another tab.
        if (owner !== remembered()) return show()
        const waiting = find(owner, day)
        if (waiting) return attach(waiting)
        view.entry = add(owner, day)
        const seen = mergedAway.findIndex((m) => m.owner === owner && m.day === day)
        if (seen >= 0) mergedAway.splice(seen, 1)
        if (result.status === "loaded" && owner !== null) view.entry.comparedAt = now
        // Text is not shown before it is known whose it is. The page is loaded again once it is.
        view.entry.saver.open(page, owner !== null ? asEntry(result) : null, seen >= 0)
        if (result.status === "outdated") page.onEvent({ status: "outdated" })
        if (result.status === "unauthorized" && !view.entry.saver.isDirty()) {
          page.onEvent({ status: "unauthorized", stored: true })
        }
        tellPages()
      }
      const existing = find(remembered(), day)
      if (existing) attach(existing)
      else void show()

      return {
        saver: () => view.entry?.saver ?? null,
        close() {
          closed = true
          pages.delete(view)
          const { entry } = view
          if (entry) sendAtOnce(entry, () => entry.saver.detach(page))
        },
      }
    },

    retry,

    sendAll,

    /**
     * Keeps the pages behind the sign-in to the person who is signed in, for as long as they show. `cameBack`:
     * the Back button loaded them, so they are covered until the server has said who that is, as they are when
     * nobody is remembered. `person`: for whom they were started. Returns how to stop.
     */
    watch(page: SignedInPage, { cameBack = false, person = { id: remembered() } as Person } = {}): () => void {
      const own = (shown = { person, ownerLeft: false, page, what: "diary", loading: false })
      checkPage({ covered: cameBack || person.id === null })
      return () => {
        if (shown === own) shown = null
      }
    },

    /** After a sign-out in this window. Other tabs hear of it themselves. */
    signedOut: () => personChanged(null),

    /** After a sign-in within the window: starts the diary of that person, and asks the server too. */
    check() {
      decide()
      checkPage({ covered: false })
    },

    /** The server refused a request of this page's person: the session is over, or someone else has signed in. */
    refused() {
      // The answer to an older question may be from before that.
      void Promise.resolve(identifying).then(() => checkPage({ covered: false }))
    },

    /**
     * Sends or stores what is unsaved and then runs `go`, which may load the window again. While some text exists
     * only in this window it waits, for as long as that takes. True when it did not have to.
     */
    async whenSafe(go: () => void): Promise<boolean> {
      storeAll()
      await sendAll(SEND_BEFORE_UPDATE_MS)
      waiting.push(go)
      goOn()
      return !waiting.includes(go)
    },

    /** True while some text exists only in this window. */
    hasUnstored: () => entries.some((e) => e.saver.isUnstored()),

    /** Keeps trying to save for as long as the app is open, whichever page is shown. */
    start() {
      if (started) return
      started = true
      void retry()
      setInterval(() => {
        // The server can also be replaced, and replaced again, while this window asks for nothing.
        doubts++
        void retry()
      }, RETRY_EVERY_MS)
      setInterval(() => {
        if (document.visibilityState === "visible") checkPage({ covered: false })
      }, ASK_EVERY_MS)
      window.addEventListener("online", () => {
        doubts++
        void retry()
        checkPage({ covered: false })
      })
      window.addEventListener("pagehide", leave)
      // The browser asks before it closes or loads a window that holds the only copy of some text.
      window.addEventListener("beforeunload", (event) => {
        if (!storeAll()) event.preventDefault()
      })
      window.addEventListener("storage", (event) => {
        if (event.key === USER_KEY) personChanged(event.newValue)
        // Also when the person was forgotten before: the account can turn out to be deleted. By now somebody else
        // can have signed in, so the storage may no longer say it.
        if (event.key === SIGNED_OUT_KEY && event.newValue !== null) personChanged(null, deletedIn(event.newValue))
      })
      // The Back button can bring a page back as it was, without what other pages stored meanwhile.
      window.addEventListener("pageshow", (event) => {
        if (!event.persisted) return
        // A page that was left starts again, for whoever is signed in by now.
        if (shown?.loading) Object.assign(shown, { loading: false, what: "nothing" })
        personChanged(storedUser())
        if (!shown?.loading) checkPage({ covered: true })
      })
      document.addEventListener("visibilitychange", () => {
        if (document.visibilityState === "hidden") leave()
        else {
          doubts++
          void retry()
          checkPage({ covered: false })
        }
      })
    },
  }
}

export const savers = createSavers()
