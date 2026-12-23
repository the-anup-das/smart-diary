import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { SIGNED_OUT_KEY, USER_KEY, type Person } from "./currentUser"
import { draftsOf, putDraft, readDrafts } from "./drafts"
import type { SaverEvent } from "./entrySaver"
import { loadEntry, type LoadResult } from "./loadEntry"
import { saveEntry, type SaveInput, type SaveResult } from "./saveEntry"
import { createSavers, type OtherDays } from "./savers"

const DAY = "2026-12-23"
const OTHER = "2026-12-20"
const START = "<p>I slep badly.</p>"
const LOADS = "loads the sign-in page"

const tick = async () => {
  for (let i = 0; i < 5; i++) await new Promise((done) => setTimeout(done))
}

function memoryStore() {
  const map = new Map<string, string>()
  const store = {
    full: false,
    getItem: (key: string) => map.get(key) ?? null,
    setItem: (key: string, value: string) => {
      if (store.full) throw new Error("QuotaExceededError")
      map.set(key, value)
    },
    removeItem: (key: string) => void map.delete(key),
  }
  return store
}

/** The server's rules for saving a day, with every person's entries. */
function createServer() {
  const rows = new Map<string, { content: string; version: number }>()
  const waiting: (() => void)[] = []
  const requests: SaveInput[] = []
  const server = {
    up: true,
    /** While true, saves are carried out but not answered. */
    hold: false,
    signedIn: "A" as string | null,
    requests,
    write: (day: string, content: string, version = 1, user = "A") => void rows.set(`${user} ${day}`, { content, version }),
    text: (day: string, user = "A") => rows.get(`${user} ${day}`)?.content,
    release: () => waiting.splice(0).forEach((answer) => answer()),
    identify: async () => (server.up ? server.signedIn : null),
    load: async (day: string): Promise<LoadResult> => {
      if (!server.up) return { status: "failed" }
      if (!server.signedIn) return { status: "unauthorized" }
      const row = rows.get(`${server.signedIn} ${day}`)
      return { status: "loaded", id: row ? "e" : null, version: row?.version ?? 0, content: row?.content ?? "" }
    },
    save: async (input: SaveInput): Promise<SaveResult> => {
      requests.push(input)
      const hold = server.hold
      const result = apply(input)
      if (hold) await new Promise<void>((answer) => waiting.push(answer))
      return hold && !server.up ? { status: "failed", reason: "network" } : result
    },
  }
  function apply({ day, content, baseVersion, userId }: SaveInput): SaveResult {
    if (!server.up) return { status: "failed", reason: "network" }
    if (!server.signedIn || (userId && userId !== server.signedIn)) return { status: "unauthorized" }
    const key = `${server.signedIn} ${day}`
    const row = rows.get(key)
    if (row && row.version !== baseVersion) return { status: "conflict", id: "e", ...row }
    const version = row ? row.version + (row.content === content ? 0 : 1) : 1
    rows.set(key, { content, version })
    return { status: "saved", id: "e", version }
  }
  return server
}

/** One window of the app. Windows of the same browser share the store. */
function createWindow(server: Pick<ReturnType<typeof createServer>, "save" | "load" | "identify"> & { up?: boolean }, store = memoryStore(), { identify = server.identify } = {}) {
  let known: string | null = null
  let signedOut = false
  const savers = createSavers({
    save: server.save,
    load: server.load,
    identify: async () => {
      const before = known
      const id = await identify()
      const answered = known === before && (id !== null || !!server.up)
      if (answered) {
        known = id
        signedOut = id === null
      }
      return { user: known, answered }
    },
    remembered: () => known,
    signedOut: () => signedOut,
    store,
  })
  // The dashboard layout, which is on every page. `views`: what the window was told to show since the diary.
  const views: string[] = []
  const people: Person[] = []
  const layout = {
    covered: false,
    cover: () => void (layout.covered = true),
    uncover: () => void (layout.covered = false),
    show: (view: string, person: Person) => {
      views.push(view)
      people.push(person)
    },
    load: () => void views.push("loads the sign-in page"),
  }
  savers.watch(layout)
  async function open(day: string) {
    const events: SaverEvent[] = []
    const page = { text: "", events, others: { count: 0, unstored: false } as OtherDays }
    const view = savers.open(day, {
      getContent: () => page.text,
      showText: (html) => void (page.text = html),
      onEvent: (event) => void events.push(event),
      onOtherDays: (others) => void (page.others = others),
    })
    await tick()
    return Object.assign(page, { close: view.close, saver: () => view.saver()! })
  }
  return { savers, open, store, layout, views, people, forget: () => void (known = null), know: () => void (identify = server.identify), signIn: (user: string) => void (known = user) }
}

const drafts = (store: ReturnType<typeof memoryStore>, user = "A") => readDrafts(draftsOf(() => user, store))
const opened = (page: { events: SaverEvent[] }) => page.events.find((e) => e.status === "opened")

describe("text that exists only in the window", () => {
  it("is kept, announced, retried and shown again when storage refuses and the page closes", async () => {
    const server = createServer()
    server.write(DAY, "<p>a</p>")
    const app = createWindow(server)
    const page = await app.open(DAY)
    app.store.full = true
    server.up = false
    page.text = "<p>a, an evening of writing</p>"
    page.close()
    await tick()

    const other = await app.open(OTHER)
    expect(other.others).toEqual({ count: 1, unstored: true })
    expect(app.savers.hasUnstored()).toBe(true)
    other.close()
    const again = await app.open(DAY)
    expect(again.text).toBe("<p>a, an evening of writing</p>")
    again.close()
    await tick()

    server.up = true
    await app.savers.retry()
    expect(server.text(DAY)).toBe("<p>a, an evening of writing</p>")
    expect(app.savers.hasUnstored()).toBe(false)
    expect((await app.open(OTHER)).others).toEqual({ count: 0, unstored: false })
  })
})

describe("leaving while a save is running", () => {
  /** "Tired." has reached the server, the corrected first word has not, and no answer came. */
  async function leaveMidSave(store = memoryStore()) {
    const server = createServer()
    server.write(DAY, START)
    const app = createWindow(server, store)
    const page = await app.open(DAY)
    server.hold = true
    page.text = "<p>I slep badly. Tired.</p>"
    void page.saver().flush()
    await tick()
    page.text = "<p>I slept badly. Tired.</p>"
    return { server, app, page }
  }
  const FINAL = "<p>I slept badly. Tired.</p>"

  it("keeps one copy when the day is opened again", async () => {
    const { server, app, page } = await leaveMidSave()
    page.close()
    const again = await app.open(DAY)
    expect(again.text).toBe(FINAL)
    server.hold = false
    server.release()
    await tick()
    expect(server.text(DAY)).toBe(FINAL)
    expect(drafts(app.store)).toEqual({})
  })

  it("keeps one copy when another day is opened", async () => {
    const { server, app, page } = await leaveMidSave()
    page.close()
    await app.open(OTHER)
    await Promise.race([app.savers.retry(), tick()])
    server.hold = false
    server.release()
    await tick()
    expect(server.text(DAY)).toBe(FINAL)
    expect(server.requests.filter((r) => r.day === DAY)).toHaveLength(2)
  })

  it.each([["the same day", DAY], ["another day", OTHER]])("keeps one copy when the window is loaded again on %s", async (_name, day) => {
    const { server, app, page } = await leaveMidSave()
    page.saver().stash()
    server.hold = false
    const next = createWindow(server, app.store)
    const opened = await next.open(day)
    await next.savers.retry()
    await tick()
    expect(server.text(DAY)).toBe(FINAL)
    if (day === DAY) expect(opened.text).toBe(FINAL)
  })

  it("never puts old text over newer text when an old request fails late", async () => {
    const server = createServer()
    server.write(DAY, "<p>a</p>")
    const app = createWindow(server)
    const first = await app.open(DAY)
    server.hold = true
    first.text = "<p>morning</p>"
    first.close()
    await tick()
    const second = await app.open(DAY)
    expect(second.text).toBe("<p>morning</p>")
    second.text = "<p>good morning, then a long afternoon</p>"
    second.close()
    server.up = false
    server.release()
    await tick()
    expect(drafts(app.store)[DAY].content).toBe("<p>good morning, then a long afternoon</p>")

    server.up = true
    server.hold = false
    server.release()
    await tick()
    await app.savers.retry()
    expect(server.text(DAY)).toBe("<p>good morning, then a long afternoon</p>")
  })
})

it("shows the text of a draft that another tab stored while the day was loading", async () => {
  const server = createServer()
  server.write(DAY, "<p>one</p>")
  const store = memoryStore()
  const [tab1, tab2] = [createWindow(server, store), createWindow(server, store)]
  const page1 = await tab1.open(DAY)
  const loading = tab2.open(DAY)
  page1.text = "<p>one two three</p>"
  page1.saver().stash()
  expect((await loading).text).toBe("<p>one two three</p>")
})

it("repeats nothing when two devices take turns", async () => {
  const server = createServer()
  server.write(DAY, "<p>Morning.</p>")
  const a = await createWindow(server).open(DAY)
  const b = await createWindow(server).open(DAY)
  const words: string[] = []
  for (let turn = 1; turn <= 4; turn++) {
    for (const [name, page] of [["a", a], ["b", b]] as const) {
      words.push(`${name}${turn}`)
      page.text = page.text.replace(/<\/p>$/, ` ${name}${turn}</p>`)
      await page.saver().flush()
    }
  }
  for (const word of ["Morning.", ...words]) expect(server.text(DAY)!.split(word)).toHaveLength(2)
})

describe("two people on one device", () => {
  it("keeps one person's draft out of the other's diary, and gives it back", async () => {
    const server = createServer()
    server.write(DAY, "<p>x</p>")
    const app = createWindow(server)
    const pageA = await app.open(DAY)
    server.signedIn = null
    pageA.text = "<p>x. Private.</p>"
    await pageA.saver().flush()
    expect(pageA.events.at(-1)).toEqual({ status: "unauthorized", stored: true })

    server.signedIn = "B"
    app.forget()
    pageA.close()
    const pageB = await app.open(DAY)
    await app.savers.retry()
    expect(pageB.text).toBe("")
    expect(pageB.others.count).toBe(0)
    expect(server.text(DAY, "B")).toBeUndefined()
    pageB.text = "<p>B's day</p>"
    pageB.close()
    await tick()
    expect(server.text(DAY, "B")).toBe("<p>B's day</p>")

    server.signedIn = "A"
    app.forget()
    const back = await app.open(DAY)
    await tick()
    expect(back.text).toBe("<p>x. Private.</p>")
    expect(server.text(DAY, "A")).toBe("<p>x. Private.</p>")
  })

  it("never shows a day that was loaded for the person before", async () => {
    const server = createServer()
    server.write(DAY, "<p>A's day</p>", 1, "A")
    server.write(DAY, "<p>B's day</p>", 1, "B")
    const app = createWindow(server)
    app.signIn("A")
    const loading = app.open(DAY) // answered for A, but B has signed in when the page asks who it is
    server.signedIn = "B"
    app.signIn("B")
    expect((await loading).text).toBe("<p>B's day</p>")
  })

  describe("when somebody signs in over them between two requests", () => {
    /** The server says whose day it answers. Who is signed in was asked a moment before. */
    function between() {
      const server = createServer()
      server.write(DAY, "<p>A's day</p>", 1, "A")
      server.write(DAY, "<p>B's day</p>", 1, "B")
      const load = async (day: string): Promise<LoadResult> => {
        const owner = server.signedIn ?? undefined
        const result = await server.load(day)
        return result.status === "loaded" ? { ...result, owner } : result
      }
      const app = createWindow({ ...server, load, identify: async () => "A" })
      app.signIn("A")
      return { server, app }
    }

    it("never takes the other person's day for theirs", async () => {
      const { server, app } = between()
      server.signedIn = "B"
      const page = await app.open(DAY)
      expect(page.text).toBe("")
      expect(page.events).toContainEqual({ status: "unauthorized", stored: true })
      expect(drafts(app.store, "A")).toEqual({})
    })

    it("fills a day that could not be loaded only with their own", async () => {
      const { server, app } = between()
      server.up = false
      const page = await app.open(DAY)
      server.up = true
      server.signedIn = "B"
      await app.savers.retry()
      expect(page.text).toBe("")
      server.signedIn = "A"
      await app.savers.retry()
      expect(page.text).toBe("<p>A's day</p>")
    })
  })

  it("opens the day of someone who signs in after the page asked who it is, while the day still loads", async () => {
    const server = createServer()
    server.write(DAY, "<p>A's day</p>", 1, "A")
    server.write(DAY, "<p>B's day</p>", 1, "B")
    let answer = () => {}
    const slow = new Promise<void>((done) => (answer = done))
    const load = async (day: string) => {
      const result = await server.load(day)
      await slow
      return result
    }
    const app = createWindow({ ...server, load })
    app.signIn("A")
    const page = await app.open(DAY)
    server.signedIn = "B" // in another tab
    app.signIn("B")
    answer()
    await tick()
    expect(page.text).toBe("<p>B's day</p>")
    expect(page.events.filter((e) => e.status === "opened")).toHaveLength(1)
    page.text = "<p>B's day. More</p>"
    await page.saver().flush()
    expect(server.text(DAY, "B")).toBe("<p>B's day. More</p>")
    expect(server.text(DAY, "A")).toBe("<p>A's day</p>")
  })

  it("stops a page that is still open when someone else signs in", async () => {
    const server = createServer()
    server.write(DAY, "<p>x</p>")
    const app = createWindow(server)
    const page = await app.open(DAY)
    server.signedIn = "B" // in another tab
    page.text = "<p>x. Private.</p>"
    await page.saver().flush()
    await app.savers.retry()
    expect(server.text(DAY, "B")).toBeUndefined()
    expect(drafts(app.store, "A")[DAY].content).toBe("<p>x. Private.</p>")
    expect(drafts(app.store, "B")).toEqual({})

    server.signedIn = "A"
    await app.savers.retry()
    await app.savers.retry()
    expect(server.text(DAY, "A")).toBe("<p>x. Private.</p>")
  })

  it("never adds the other person's day to a text when it asks the server again before a save", async () => {
    const server = createServer()
    server.write(DAY, "<p>x</p>")
    server.write(DAY, "<p>B's day</p>", 1, "B")
    const app = createWindow(server)
    const page = await app.open(DAY)
    server.up = false
    page.text = "<p>x. Private.</p>"
    await page.saver().flush()
    server.up = true
    server.signedIn = "B" // in another tab
    await page.saver().flush()
    await tick()
    expect(page.text).toBe("<p>x. Private.</p>")
    expect(drafts(app.store, "A")[DAY].content).toBe("<p>x. Private.</p>")
    expect(app.views).toEqual([LOADS])
  })

  it("sends a page away once its text is stored, so the other person cannot read it", async () => {
    const server = createServer()
    server.write(DAY, "<p>x</p>")
    const app = createWindow(server)
    const page = await app.open(DAY)
    server.signedIn = "B"
    page.text = "<p>x. Private.</p>"
    await page.saver().flush()
    await tick()
    expect(app.views).toEqual([LOADS])
    expect(drafts(app.store, "A")[DAY].content).toBe("<p>x. Private.</p>")
  })

  it("also sends an untouched page away", async () => {
    const server = createServer()
    const app = createWindow(server)
    await app.open(DAY)
    server.signedIn = "B"
    app.signIn("B") // in another tab, which shares the remembered id
    await app.savers.retry()
    expect(app.views).toEqual([LOADS])
    expect(drafts(app.store, "A")).toEqual({})
  })

  it("shows the other person's own diary, in the same window, while its text cannot be stored", async () => {
    const server = createServer()
    server.write(DAY, "<p>x</p>")
    const app = createWindow(server)
    const page = await app.open(DAY)
    app.store.full = true
    server.signedIn = "B"
    page.text = "<p>x. Private.</p>"
    await page.saver().flush()
    await tick()
    expect(app.views).toEqual(["diary"])
    page.close() // as the page starts again
    expect((await app.open(DAY)).text).toBe("")
    expect(app.savers.hasUnstored()).toBe(true)
  })

  it("sends the page away when the session was ended on another device", async () => {
    const server = createServer()
    const app = createWindow(server)
    const page = await app.open(DAY)
    server.signedIn = null
    page.text = "<p>x</p>"
    await page.saver().flush()
    await app.savers.retry()
    expect(app.views).toEqual([LOADS])
    expect(drafts(app.store, "A")[DAY].content).toBe("<p>x</p>")
  })

  it("keeps text the device refuses to store in the window until its owner returns", async () => {
    const server = createServer()
    server.write(DAY, "<p>x</p>")
    const app = createWindow(server)
    const page = await app.open(DAY)
    app.store.full = true
    server.signedIn = "B"
    page.text = "<p>x. Private.</p>"
    page.close()
    await tick()
    await app.savers.retry()
    expect((await app.open(DAY)).text).toBe("")
    expect(app.savers.hasUnstored()).toBe(true)
    server.signedIn = "A"
    app.forget()
    expect((await app.open(DAY)).text).toBe("<p>x. Private.</p>")
  })
})

describe("sending everything before somebody signs out", () => {
  const LIMIT = 50

  it("waits for a save that is running and sends what was written since", async () => {
    const server = createServer()
    server.write(DAY, START)
    const app = createWindow(server)
    const page = await app.open(DAY)
    server.hold = true
    page.text = "<p>I slept badly.</p>"
    void page.saver().flush()
    await tick()
    page.text = "<p>I slept badly. Tired.</p>"
    page.close()
    const unsaved = app.savers.sendAll(1000)
    server.hold = false
    server.release()
    expect(await unsaved).toBe(false)
    expect(server.text(DAY)).toBe("<p>I slept badly. Tired.</p>")
    expect(drafts(app.store)).toEqual({})
  })

  it("sends drafts that no page has opened", async () => {
    const server = createServer()
    const app = createWindow(server)
    app.signIn("A")
    putDraft(OTHER, { content: "<p>offline</p>", baseVersion: 0, savedAt: 1 }, draftsOf(() => "A", app.store))
    expect(await app.savers.sendAll(LIMIT)).toBe(false)
    expect(server.text(OTHER)).toBe("<p>offline</p>")
  })

  it("does not wait for a server that does not answer, and says that text is left", async () => {
    const server = createServer()
    const app = createWindow(server)
    const page = await app.open(DAY)
    server.hold = true
    page.text = "<p>a</p>"
    page.close()
    expect(await app.savers.sendAll(LIMIT)).toBe(true)
    expect(drafts(app.store)[DAY].content).toBe("<p>a</p>")
  })

  it("says that text is left when it cannot be sent", async () => {
    const server = createServer()
    const app = createWindow(server)
    const page = await app.open(DAY)
    server.up = false
    page.text = "<p>a</p>"
    page.close()
    expect(await app.savers.sendAll(LIMIT)).toBe(true)
  })

  it("does not count what another person left on this device", async () => {
    const server = createServer()
    const app = createWindow(server)
    app.signIn("A")
    putDraft(DAY, { content: "<p>b</p>", baseVersion: 0, savedAt: 1 }, draftsOf(() => "B", app.store))
    expect(await app.savers.sendAll(LIMIT)).toBe(false)
    expect(Object.keys(drafts(app.store, "B"))).toEqual([DAY])
  })

  it("gives the next person nothing of a save that was still being prepared", async () => {
    const server = createServer()
    server.write(DAY, "<p>x</p>")
    let answer = () => {}
    let slow: Promise<void> | null = null
    const load = async (day: string) => {
      const result = await server.load(day)
      await slow
      return result
    }
    const app = createWindow({ ...server, load, identify: server.identify })
    const page = await app.open(DAY)
    server.up = false
    page.text = "<p>x. Private.</p>"
    await page.saver().flush() // the next save first compares the day with the server
    server.up = true
    slow = new Promise<void>((done) => (answer = done))
    expect(await app.savers.sendAll(LIMIT)).toBe(true)
    server.signedIn = "B"
    app.forget()
    app.signIn("B")
    answer()
    await tick()
    expect(server.text(DAY, "B")).toBeUndefined()
    expect(drafts(app.store, "A")[DAY].content).toBe("<p>x. Private.</p>")
    expect(drafts(app.store, "B")).toEqual({})
  })
})

describe("when the person changes in another tab", () => {
  const listeners = new Map<string, (event: unknown) => void>()
  const target = { addEventListener: (name: string, run: (event: unknown) => void) => void listeners.set(name, run) }
  let app: ReturnType<typeof createWindow>
  /** Another tab stored who is signed in, or removed it. */
  function personIs(id: string | null) {
    if (id === null) app.forget()
    else app.signIn(id)
    listeners.get("storage")!({ key: USER_KEY, newValue: id })
  }

  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] })
    vi.stubGlobal("window", target)
    vi.stubGlobal("document", { ...target, visibilityState: "visible" })
  })
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.useRealTimers()
  })

  /** A window on any page: only the editor opens a day. */
  function windowOfA() {
    const server = createServer()
    server.write(DAY, "<p>x</p>")
    app = createWindow(server, memoryStore())
    app.signIn("A")
    app.savers.watch(app.layout)
    app.savers.start()
    return { server, app }
  }
  async function writing() {
    const { server, app } = windowOfA()
    const page = await app.open(DAY)
    page.text = "<p>x. Private.</p>"
    server.signedIn = null
    return { server, app, page }
  }

  it("takes a page without an editor away, once, when they sign out", () => {
    const { app } = windowOfA()
    personIs(null)
    personIs(null)
    expect(app.views).toEqual([LOADS])
  })

  it("takes it away when someone else signs in", () => {
    const { app } = windowOfA()
    personIs("B")
    expect(app.views).toEqual([LOADS])
  })

  it("leaves it when the same person signs in again, or something else is stored", () => {
    const { app } = windowOfA()
    personIs("A")
    listeners.get("storage")!({ key: "theme", newValue: null })
    expect(app.views).toEqual([])
  })

  it("stores what is still being written first", async () => {
    const { app } = await writing()
    personIs(null)
    expect(app.views).toEqual([LOADS])
    expect(drafts(app.store, "A")[DAY].content).toBe("<p>x. Private.</p>")
  })

  describe("while text exists only in this window", () => {
    async function onlyHere() {
      const { server, app, page } = await writing()
      app.store.full = true
      return { server, app, page }
    }
    /** The person as other tabs changed them. */
    function change(server: ReturnType<typeof createServer>, id: string | null) {
      server.signedIn = id
      personIs(id)
    }

    it("shows nothing until the server has said that nobody is signed in, and then the sign-in form", async () => {
      const { server, app, page } = await onlyHere()
      server.up = false
      change(server, null)
      expect(app.views).toEqual(["nothing"])
      page.close()
      await tick()
      vi.advanceTimersByTime(60_000)
      await tick()
      expect(app.views).toEqual(["nothing"])
      server.up = true
      await app.savers.retry()
      expect(app.views).toEqual(["nothing", "signIn"])
      expect(app.savers.hasUnstored()).toBe(true)
    })

    it("asks the server at once, also when an older question is still on its way", async () => {
      const { server, app } = await onlyHere()
      void app.savers.retry()
      change(server, null)
      await tick()
      expect(app.views).toEqual(["nothing", "signIn"])
    })

    it("decides anew each time: a false 401, the person again, a sign-out, somebody else, nobody, the person", async () => {
      const { server, app, page } = await onlyHere()
      server.signedIn = null
      app.savers.check()
      await tick()
      expect(app.views).toEqual(["signIn"])
      server.signedIn = "A"
      app.savers.check()
      await tick()
      expect(app.views.splice(0)).toEqual(["signIn", "diary"])
      page.close()
      server.up = false // so that it is not saved
      change(server, null)
      expect(app.views.splice(0)).toEqual(["nothing"])
      change(server, "B")
      expect(app.views.splice(0)).toEqual(["diary"])
      change(server, null)
      expect(app.views.splice(0)).toEqual(["nothing"])
      change(server, "A")
      expect(app.views.splice(0)).toEqual(["diary"])
      server.up = true
      await app.savers.retry()
      expect(server.text(DAY)).toBe("<p>x. Private.</p>")
      expect(server.text(DAY, "B")).toBeUndefined()
      change(server, "B")
      expect(app.views).toEqual([LOADS]) // nothing holds the window any more
    })

    it("asks before the page is closed or loaded again", async () => {
      const { app } = await onlyHere()
      const leave = () => {
        const event = { preventDefault: vi.fn() }
        listeners.get("beforeunload")!(event)
        return event.preventDefault.mock.calls.length > 0
      }
      expect(leave()).toBe(true)
      app.store.full = false
      expect(leave()).toBe(false)
      expect(drafts(app.store, "A")[DAY].content).toBe("<p>x. Private.</p>")
    })
  })

  describe("a new version of the app", () => {
    it("waits while text exists only in this window, and goes on once it is stored", async () => {
      const { server, app } = await writing()
      server.signedIn = "A"
      server.up = false
      app.store.full = true
      const reload = vi.fn()
      expect(await app.savers.whenSafe(reload)).toBe(false)
      await app.savers.retry()
      expect(reload).not.toHaveBeenCalled()
      app.store.full = false
      await app.savers.retry()
      expect(reload).toHaveBeenCalledTimes(1)
      await app.savers.retry()
      expect(reload).toHaveBeenCalledTimes(1)
    })

    it("goes on once the text is saved", async () => {
      const { server, app, page } = await writing()
      server.signedIn = "A"
      server.up = false
      app.store.full = true
      const reload = vi.fn()
      await app.savers.whenSafe(reload)
      server.up = true
      await page.saver().flush()
      expect(reload).toHaveBeenCalledTimes(1)
      expect(server.text(DAY)).toBe("<p>x. Private.</p>")
    })

    it("sends what is unsaved first, and stores what is typed meanwhile", async () => {
      const { server, app, page } = await writing()
      server.signedIn = "A"
      const reload = vi.fn(() => expect(drafts(app.store, "A")[DAY]?.content).toBe("<p>x. Private. More.</p>"))
      const done = app.savers.whenSafe(reload)
      await Promise.resolve()
      page.text = "<p>x. Private. More.</p>"
      expect(await done).toBe(true)
      expect(reload).toHaveBeenCalledTimes(1)
      expect(server.text(DAY)).toBe("<p>x. Private.</p>")
    })

    it("also waits for text whose writer is not known yet", async () => {
      const server = createServer()
      server.up = false
      const { savers, open, store } = createWindow(server)
      const page = await open(DAY)
      store.full = true
      page.text = "<p>Offline.</p>"
      const reload = vi.fn()
      expect(await savers.whenSafe(reload)).toBe(false)
      store.full = false
      await savers.retry()
      expect(reload).toHaveBeenCalledTimes(1)
    })

    it("does not wait when nothing is unsaved", async () => {
      const { app } = windowOfA()
      const reload = vi.fn()
      expect(await app.savers.whenSafe(reload)).toBe(true)
      expect(reload).toHaveBeenCalledTimes(1)
    })
  })

  it("stores nothing of a deleted account again, and removes what is stored", async () => {
    const { app } = await writing()
    putDraft(OTHER, { content: "<p>older</p>", baseVersion: 1, savedAt: 1 }, draftsOf(() => "A", app.store))
    putDraft(OTHER, { content: "<p>b</p>", baseVersion: 1, savedAt: 1 }, draftsOf(() => "B", app.store))
    app.store.setItem(SIGNED_OUT_KEY, "deleted A")
    personIs(null)
    expect(app.views).toEqual([LOADS])
    listeners.get("pagehide")!({})
    expect(drafts(app.store, "A")).toEqual({})
    expect(Object.keys(drafts(app.store, "B"))).toEqual([OTHER])
  })

  it("takes away a page the browser kept as it was and shows again", () => {
    const { app } = windowOfA()
    app.store.setItem(USER_KEY, "A")
    listeners.get("pageshow")!({ persisted: true })
    app.store.removeItem(USER_KEY)
    app.forget()
    listeners.get("pageshow")!({ persisted: false })
    expect(app.views).toEqual([])
    listeners.get("pageshow")!({ persisted: true })
    expect(app.views).toEqual([LOADS])
    listeners.get("pageshow")!({ persisted: true }) // Back again, to the page that was just left
    expect(app.views).toEqual([LOADS, LOADS])
  })

  it("stores nothing of a deleted account when the page goes before it has heard of that", async () => {
    const { app } = await writing()
    app.store.setItem(SIGNED_OUT_KEY, "deleted A")
    listeners.get("pagehide")!({})
    expect(drafts(app.store, "A")).toEqual({})
  })

  it("removes the drafts of a deleted account also when the session was found over first", async () => {
    const { app } = await writing()
    personIs(null)
    expect(Object.keys(drafts(app.store, "A"))).toEqual([DAY])
    app.store.setItem(SIGNED_OUT_KEY, "deleted A")
    listeners.get("storage")!({ key: SIGNED_OUT_KEY, newValue: "deleted A" })
    listeners.get("storage")!({ key: SIGNED_OUT_KEY, newValue: null }) // somebody signs in
    expect(drafts(app.store, "A")).toEqual({})
    expect(app.views).toEqual([LOADS])
  })

  it("stores nothing of a deleted account again when it hears of that only after somebody has signed in", async () => {
    const { app, page } = await writing()
    putDraft(OTHER, { content: "<p>older</p>", baseVersion: 1, savedAt: 1 }, draftsOf(() => "A", app.store))
    app.store.setItem(USER_KEY, "B") // which took the mark away
    listeners.get("storage")!({ key: SIGNED_OUT_KEY, newValue: "deleted A" })
    personIs(null)
    personIs("B")
    page.close()
    listeners.get("pagehide")!({})
    expect(drafts(app.store, "A")).toEqual({})
  })

  it("starts a page that was left again when its person has signed in by the time it comes back", async () => {
    const { app } = windowOfA()
    personIs(null)
    expect(app.views.splice(0)).toEqual([LOADS])
    app.signIn("A")
    app.store.setItem(USER_KEY, "A")
    listeners.get("pageshow")!({ persisted: true })
    expect(app.views).toEqual(["diary"])
  })

  it("covers a page that came back until the server has said who is signed in", async () => {
    const { server, app } = windowOfA()
    app.store.setItem(USER_KEY, "A")
    listeners.get("pageshow")!({ persisted: true })
    expect(app.layout.covered).toBe(true)
    await tick()
    expect(app.layout.covered).toBe(false)
    server.up = false // which says nothing about who is signed in
    app.savers.watch(app.layout, { cameBack: true })
    expect(app.layout.covered).toBe(true)
    await tick()
    expect([app.layout.covered, app.views]).toEqual([false, []])
    server.up = true
    server.signedIn = null
    app.savers.watch(app.layout, { cameBack: true })
    await tick()
    expect([app.layout.covered, app.views]).toEqual([true, [LOADS]])
  })

  it("leaves a page that starts with nobody remembered and nobody signed in, before it can be read", async () => {
    const { server, app } = windowOfA()
    await tick()
    app.forget()
    server.signedIn = null
    app.savers.watch(app.layout)
    expect(app.layout.covered).toBe(true)
    await tick()
    expect([app.layout.covered, app.views]).toEqual([true, [LOADS]])
  })

  it("notices within a minute that the session was ended elsewhere, on a page that asks for nothing", async () => {
    const { server, app } = windowOfA()
    await tick()
    server.signedIn = null
    server.up = false // a server that cannot be reached is no sign of that
    vi.advanceTimersByTime(60_000)
    await tick()
    expect(app.views).toEqual([])
    server.up = true
    vi.advanceTimersByTime(60_000)
    await tick()
    expect(app.views).toEqual([LOADS])
  })

  it("asks who is signed in when the server refuses a request, also after a question that is still on its way", async () => {
    const { server, app } = windowOfA()
    await tick()
    const older = app.savers.retry()
    app.savers.check()
    server.signedIn = "B"
    app.savers.refused()
    await older
    await tick()
    expect(app.views).toEqual([LOADS])
  })

  it("stays when that was a mistake", async () => {
    const { app } = windowOfA()
    app.layout.covered = false
    app.savers.refused()
    expect(app.layout.covered).toBe(false)
    await tick()
    expect([app.layout.covered, app.views]).toEqual([false, []])
  })

  it("says whose pages it starts, and never turns one person into another", async () => {
    const { server, app } = windowOfA()
    const page = await app.open(DAY)
    app.forget()
    const person: Person = { id: null }
    app.savers.watch(app.layout, { person })
    await tick()
    expect(person).toEqual({ id: "A" }) // once the server had said so
    server.up = false
    app.store.full = true
    page.text = "<p>x. Private.</p>"
    personIs("B")
    expect(app.views).toEqual(["diary"])
    expect(app.people).toEqual([{ id: "B" }])
    expect(person).toEqual({ id: "A" })
  })

  it("has nothing to take away on the sign-in page", () => {
    const { app } = windowOfA()
    app.savers.watch(app.layout)() // the layout is gone
    personIs(null)
    expect(app.views).toEqual([])
  })
})

describe("text written before it is known who is signed in", () => {
  it("is added to the day of the person who signs in, never put over it", async () => {
    const server = createServer()
    server.write(DAY, "<p>A's day</p>", 1, "A")
    server.write(DAY, "<p>B's day</p>", 1, "B")
    server.signedIn = "B"
    const app = createWindow(server, memoryStore(), { identify: async () => null })
    const page = await app.open(DAY)
    expect(page.text).toBe("")
    expect(opened(page)).toMatchObject({ loaded: false })
    page.text = "<p>B's words</p>"
    await page.saver().flush()
    expect(server.requests).toHaveLength(0)
    page.close()
    await tick()

    server.signedIn = "A"
    app.know()
    await app.savers.retry()
    await tick()
    expect(server.text(DAY, "A")).toBe("<p>A's day</p><hr><p>B's words</p>")
  })
})

describe("drafts from before", () => {
  it("are saved without an editor, one round at a time", async () => {
    const server = createServer()
    const app = createWindow(server)
    putDraft(OTHER, { content: "<p>written offline</p>", baseVersion: 0, savedAt: 1 }, app.store)
    await Promise.all([app.savers.retry(), app.savers.retry()])
    expect(server.text(OTHER)).toBe("<p>written offline</p>")
    expect(server.requests).toHaveLength(1)
    expect(drafts(app.store)).toEqual({})
  })

  it("never replace an entry whose version they do not know", async () => {
    const server = createServer()
    server.write(OTHER, "<p>theirs</p>")
    const app = createWindow(server)
    putDraft(OTHER, { content: "<p>old</p>", baseVersion: null, savedAt: 1 }, app.store)
    await app.savers.retry()
    expect(server.text(OTHER)).toBe("<p>theirs</p><hr><p>old</p>")
    const page = await app.open(OTHER)
    expect(opened(page)).toMatchObject({ merged: true })
    page.close()
    expect(opened(await app.open(OTHER))).toMatchObject({ merged: false })
  })

  it("follow another tab that writes on in the same day", async () => {
    const server = createServer()
    server.write(DAY, "<p>one two</p>")
    const store = memoryStore()
    const [tab1, tab2] = [createWindow(server, store), createWindow(server, store)]
    const page = await tab1.open(DAY)
    await tab2.open(OTHER)
    server.up = false
    page.text = "<p>one two three</p>"
    await page.saver().flush()
    await tab2.savers.retry()
    page.text = "<p>won two three</p>"
    await page.saver().flush()
    await tab2.savers.retry()
    expect(drafts(store)[DAY].content).toBe("<p>won two three</p>")
    server.up = true
    await tab2.savers.retry()
    await page.saver().flush()
    expect(server.text(DAY)).toBe("<p>won two three</p>")
    expect(page.events.some((e) => e.status === "conflict")).toBe(false)
  })

  it("are not sent again and again when the server refuses them", async () => {
    const store = memoryStore()
    let requests = 0
    const savers = createSavers({
      save: async () => (requests++, { status: "failed", reason: "http_422" }),
      load: async () => ({ status: "loaded", id: null, version: 0, content: "" }),
      identify: async () => ({ user: "A", answered: true }),
      remembered: () => "A",
      store,
    })
    putDraft(OTHER, { content: "<p>too long</p>", baseVersion: 0, savedAt: 1 }, draftsOf(() => "A", store))
    await savers.retry()
    await savers.retry()
    expect(requests).toBe(1)
    expect(drafts(store)[OTHER].content).toBe("<p>too long</p>")
  })
})

describe("a day that could not be loaded", () => {
  it("fills an untouched page as soon as the server answers", async () => {
    const server = createServer()
    server.write(DAY, "<p>already here</p>")
    server.up = false
    const app = createWindow(server)
    const page = await app.open(DAY)
    expect(opened(page)).toMatchObject({ loaded: false })
    server.up = true
    await app.savers.retry()
    expect(page.text).toBe("<p>already here</p>")
    expect(page.events.at(-1)).toMatchObject({ status: "opened", loaded: true })
  })

  it("adds what was typed meanwhile to the server's text", async () => {
    const server = createServer()
    server.write(DAY, "<p>already here</p>")
    server.up = false
    const app = createWindow(server)
    const page = await app.open(DAY)
    page.text = "<p>typed</p>"
    await page.saver().flush()
    server.up = true
    await app.savers.retry()
    expect(page.text).toBe("<p>already here</p><hr><p>typed</p>")
    expect(server.text(DAY)).toBe(page.text)
  })
})

describe("a server that is older than the page", () => {
  const TEXT = "<p>written on another device</p>"

  /**
   * Before versions: a save replaces the day, whatever it was written on, and leaves its version as it was.
   * No answer has a version, and the address for saves that name one does not exist.
   */
  function createHttpServer() {
    const server = {
      old: true,
      up: true,
      rows: new Map<string, { content: string; version: number }>([[DAY, { content: TEXT, version: 4 }], [OTHER, { content: TEXT, version: 2 }]]),
      saves: 0,
      /** Every request, saves with the version they were written on. */
      requests: [] as string[],
      /** Loads are answered once this is done. */
      loading: Promise.resolve(),
      fetch: (async (url: string, init: RequestInit = {}) => {
        server.requests.push(init.method === "POST"
          ? `${url} on ${JSON.parse(init.body as string).base_version}${init.keepalive ? ", kept alive" : ""}` : "load")
        if (init.method !== "POST") await server.loading
        if (!server.up) throw new TypeError("fetch failed")
        const reply = (status: number, body: object) => new Response(JSON.stringify(body), { status })
        const versioned = (version: number) => (server.old ? {} : { version })
        if (init.method !== "POST") {
          const row = server.rows.get(new URL(url, "http://x").searchParams.get("date")!)
          return reply(200, { content: row?.content ?? "", id: row ? "e" : null, ...versioned(row?.version ?? 0) })
        }
        if (server.old && url !== "/api/entries") return reply(405, { detail: "Method Not Allowed" })
        server.saves++
        const { date, content, base_version } = JSON.parse(init.body as string)
        const row = server.rows.get(date) ?? { content: "", version: 0 }
        if (!server.old && row.version !== base_version) return reply(409, { detail: { code: "stale_entry", id: "e", ...row } })
        const version = server.old ? row.version : row.version + 1
        server.rows.set(date, { content, version })
        return reply(200, { success: true, id: "e", ...versioned(version) })
      }) as typeof fetch,
    }
    return server
  }
  const windowOn = (server: ReturnType<typeof createHttpServer>, store = memoryStore()) =>
    createWindow({ save: (i) => saveEntry(i, server.fetch), load: (d) => loadEntry(d, server.fetch), identify: async () => "A" }, store)

  it("shows its text and never changes it, however much is typed, retried and left", async () => {
    const server = createHttpServer()
    const app = windowOn(server)
    putDraft(OTHER, { content: "<p>a stored draft</p>", baseVersion: 2, savedAt: 1, base: TEXT }, draftsOf(() => "A", app.store))
    const page = await app.open(DAY)
    expect(page.text).toBe(TEXT)
    expect(page.events.at(-1)).toEqual({ status: "outdated" })
    page.text = "<p>written on another device, and here</p>"
    await page.saver().flush()
    expect(page.events.at(-1)).toEqual({ status: "failed", stored: true })
    await app.savers.retry()
    page.close()
    await tick()
    await app.savers.retry()
    const again = await windowOn(server, app.store).open(DAY)
    expect(again.text).toBe("<p>written on another device, and here</p>")
    expect(server.saves).toBe(0)
    expect(drafts(app.store)[DAY].content).toBe("<p>written on another device, and here</p>")

    server.old = false
    await app.savers.retry()
    await tick()
    expect(server.rows.get(DAY)!.content).toBe("<p>written on another device, and here</p>")
    expect(server.rows.get(OTHER)!.content).toBe("<p>a stored draft</p>")
    expect(drafts(app.store)).toEqual({})
  })

  it("sends nothing after the server was replaced while the page was open", async () => {
    const server = createHttpServer()
    server.old = false
    const page = await windowOn(server).open(DAY)
    server.up = false
    page.text = "<p>written on another device, too</p>"
    await page.saver().flush()
    server.up = true
    server.old = true
    server.rows.set(DAY, { content: "<p>newer text</p>", version: 5 })
    await page.saver().flush()
    expect(server.saves).toBe(0)
    expect(server.rows.get(DAY)!.content).toBe("<p>newer text</p>")
    expect(page.events.some((e) => e.status === "outdated")).toBe(true)
  })

  it("does not change its text when the server was replaced unnoticed, and saves once it is new again", async () => {
    const server = createHttpServer()
    server.old = false
    const app = windowOn(server)
    const page = await app.open(DAY)
    server.old = true // nothing failed in between
    page.text = "<p>written on another device. One</p>"
    await page.saver().flush()
    page.text = "<p>written on another device. One two</p>"
    await page.saver().flush()
    expect(server.saves).toBe(0)
    expect(server.rows.get(DAY)!.content).toBe(TEXT)
    expect(page.events.filter((e) => e.status === "outdated")).toHaveLength(1)
    expect(page.events.at(-1)).toEqual({ status: "failed", stored: true })
    expect(drafts(app.store)[DAY].content).toBe("<p>written on another device. One two</p>")

    server.old = false
    await app.savers.retry()
    expect(server.rows.get(DAY)!.content).toBe("<p>written on another device. One two</p>")
    expect(page.events.at(-1)).toMatchObject({ status: "saved" })
  })

  describe("while someone writes on a page from before", () => {
    const EVENING = `${TEXT}<p>A whole evening.</p>`
    const BOTH = `${EVENING}<hr><p>One line.</p>`

    /** A line that could not be sent to the older server, and an evening of writing that did not raise the version. */
    async function writeOnBoth() {
      const server = createHttpServer()
      server.old = false
      const app = windowOn(server)
      const page = await app.open(DAY)
      server.old = true
      page.text = `${TEXT}<p>One line.</p>`
      await page.saver().flush()
      server.rows.set(DAY, { content: EVENING, version: 4 })
      return { server, app, page }
    }

    it("keeps both texts when the open page saves again", async () => {
      const { server, app, page } = await writeOnBoth()
      server.old = false
      await app.savers.retry()
      expect(server.rows.get(DAY)!.content).toBe(BOTH)
      expect(page.text).toBe(BOTH)
      expect(page.events).toContainEqual({ status: "conflict", kind: "both" })
    })

    it("keeps both texts when the draft is opened on a new page", async () => {
      const { server, app } = await writeOnBoth()
      server.old = false
      const page = await windowOn(server, app.store).open(DAY)
      expect(page.text).toBe(BOTH)
      expect(server.rows.get(DAY)!.content).toBe(BOTH)
    })

    it("keeps both texts when the draft is sent without a page", async () => {
      const { server, app } = await writeOnBoth()
      server.old = false
      const next = windowOn(server, app.store)
      next.signIn("A")
      await next.savers.retry()
      expect(server.rows.get(DAY)!.content).toBe(BOTH)
    })

    it("compares each day itself, not only the one that is opened", async () => {
      const { server, app, page } = await writeOnBoth()
      page.close()
      await tick()
      server.old = false
      await app.open(OTHER)
      await app.savers.retry()
      expect(server.rows.get(DAY)!.content).toBe(BOTH)
    })
  })

  describe("when the page is left", () => {
    const listeners = new Map<string, (event?: unknown) => void>()
    const target = { addEventListener: (name: string, run: () => void) => void listeners.set(name, run) }
    const browser = { ...target, visibilityState: "visible" }
    const SENT = (version: number) => `/api/entries/versioned on ${version}, kept alive`

    beforeEach(() => {
      vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] })
      vi.stubGlobal("window", target)
      vi.stubGlobal("document", browser)
    })
    afterEach(() => {
      vi.unstubAllGlobals()
      vi.useRealTimers()
    })

    /** What a browser does when a tab is closed, or when the person goes to another app. */
    function hide({ closing = true } = {}) {
      browser.visibilityState = "hidden"
      listeners.get("visibilitychange")!()
      if (closing) listeners.get("pagehide")!()
    }
    function comeBack() {
      browser.visibilityState = "visible"
      listeners.get("visibilitychange")!()
    }

    /** A day that was saved once, 20 seconds and a round before the last words. */
    async function writeAgainAfterARound() {
      const server = createHttpServer()
      server.old = false
      const app = windowOn(server)
      app.savers.start()
      const page = await app.open(DAY)
      page.text = `${TEXT}<p>One.</p>`
      await page.saver().flush()
      vi.advanceTimersByTime(20_000)
      await tick()
      page.text = `${TEXT}<p>One. Two.</p>`
      server.requests.length = 0
      return { server, app, page }
    }

    it("sends the last words at once, in one request", async () => {
      const { server, app } = await writeAgainAfterARound()
      hide()
      expect(server.requests).toEqual([SENT(5)])
      expect(drafts(app.store)[DAY].content).toBe(`${TEXT}<p>One. Two.</p>`)
      await tick()
      expect(server.requests).toHaveLength(1)
      expect(server.rows.get(DAY)).toEqual({ content: `${TEXT}<p>One. Two.</p>`, version: 6 })
    })

    it("sends them at once when another page of the app is opened", async () => {
      const { server, page } = await writeAgainAfterARound()
      page.close()
      expect(server.requests).toEqual([SENT(5)])
    })

    it("shows one copy when the person comes back", async () => {
      const { server, app, page } = await writeAgainAfterARound()
      hide({ closing: false })
      await tick()
      comeBack()
      await tick()
      expect(page.text).toBe(`${TEXT}<p>One. Two.</p>`)
      expect(server.requests.filter((r) => r !== "load")).toEqual([SENT(5)])
      expect(page.events.some((e) => e.status === "conflict")).toBe(false)
      expect(drafts(app.store)).toEqual({})
      page.text = `${TEXT}<p>One. Two. Three.</p>`
      await page.saver().flush()
      expect(server.rows.get(DAY)!.content).toBe(`${TEXT}<p>One. Two. Three.</p>`)
    })

    it("does not wait for a comparison that is still loading", async () => {
      const { server, page } = await writeAgainAfterARound()
      server.loading = new Promise(() => {})
      void page.saver().flush()
      await tick()
      expect(server.requests).toEqual(["load"])
      hide()
      await tick()
      expect(server.requests).toEqual(["load", SENT(5)])
    })

    it("sends nothing to a server that is known to be older", async () => {
      const { server, app, page } = await writeAgainAfterARound()
      server.old = true
      await page.saver().flush()
      server.requests.length = 0
      page.text = `${TEXT}<p>One. Two. Three.</p>`
      hide()
      await tick()
      expect(server.requests.filter((r) => r !== "load")).toEqual([])
      expect(server.rows.get(DAY)!.content).toBe(`${TEXT}<p>One.</p>`)
      expect(drafts(app.store)[DAY].content).toBe(`${TEXT}<p>One. Two. Three.</p>`)
    })

    it("loads a day first that was never compared", async () => {
      const server = createHttpServer()
      server.old = false
      server.up = false
      const app = windowOn(server)
      app.savers.start()
      const page = await app.open(DAY)
      server.up = true
      server.requests.length = 0
      page.text = "<p>Offline.</p>"
      hide()
      expect(server.requests).toEqual(["load"])
      await tick()
      expect(server.rows.get(DAY)!.content).toBe(`${TEXT}<hr><p>Offline.</p>`)
    })

    it("does not put the last words over a text that is known to be another one", async () => {
      const { server, page } = await writeAgainAfterARound()
      server.rows.set(DAY, { content: `${TEXT}<p>One.</p><p>A whole evening.</p>`, version: 5 })
      const answer = server.fetch
      server.fetch = (async (url: string, init?: RequestInit) => {
        if (init?.method === "POST") throw new TypeError("fetch failed")
        return answer(url, init)
      }) as typeof fetch
      await page.saver().flush() // the text is compared, and the save that follows is lost
      server.fetch = answer
      hide()
      await tick()
      expect(server.rows.get(DAY)!.content).toContain("A whole evening.")
      expect(server.rows.get(DAY)!.content).toContain("Two.")
    })

    it("asks first who is signed in after the session has ended", async () => {
      const { server, page } = await writeAgainAfterARound()
      const answer = server.fetch
      server.fetch = (async () => new Response("{}", { status: 401 })) as unknown as typeof fetch
      await page.saver().flush()
      server.fetch = answer
      server.requests.length = 0
      hide()
      expect(server.requests).toEqual(["load"])
    })
  })

  it("does not take a deleted day for another text", async () => {
    const server = createHttpServer()
    server.old = false
    const app = windowOn(server)
    const page = await app.open(DAY)
    server.up = false
    page.text = `${TEXT}<p>One line.</p>`
    await page.saver().flush()
    server.up = true
    server.rows.delete(DAY)
    await app.savers.retry()
    expect(server.rows.get(DAY)!.content).toBe(`${TEXT}<p>One line.</p>`)
    expect(page.events.some((e) => e.status === "conflict")).toBe(false)
  })

  it("fills a page that could not be loaded, and goes on once the server has versions", async () => {
    const server = createHttpServer()
    server.up = false
    const app = windowOn(server)
    const page = await app.open(DAY)
    server.up = true
    await app.savers.retry()
    expect(page.text).toBe(TEXT)
    const shown = page.events.length
    await app.savers.retry()
    expect(page.events).toHaveLength(shown)
    server.old = false
    await app.savers.retry()
    expect(page.events.at(-1)).toMatchObject({ status: "opened", loaded: true })
    page.text = "<p>written on another device. More</p>"
    await page.saver().flush()
    expect(server.rows.get(DAY)!.content).toBe("<p>written on another device. More</p>")
  })
})
