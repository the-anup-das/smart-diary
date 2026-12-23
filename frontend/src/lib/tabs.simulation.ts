/**
 * Plays random sequences of two people using a few tabs of one browser: signing in, out and over each other,
 * sessions that end, Back, reloads, updates and deleted accounts, with storage and a network that may refuse.
 *
 * Every page gets its own copy of the real modules, as in a browser. Only the dashboard layout, the routes and
 * the server are stand-ins. Time is simulated, and the same seed always plays the same sequence.
 */
import { AsyncLocalStorage } from "node:async_hooks"
import { vi } from "vitest"
import type { Person } from "./currentUser"
import type { OpenDay } from "./savers"
import { createClock, createRandom } from "./savers.simulation"

export type TabSetup = {
  tabs: 2 | 3
  /** What the browser refuses to store: nothing, the drafts, or anything at all. */
  refuses: "nothing" | "drafts" | "everything"
  /** The network comes and goes. */
  offline?: boolean
  /** Pages can be brought back as they were. */
  pageMemory?: boolean
}

export type TabOutcome = { problems: string[]; trace: string[]; words: number; steps: Record<string, number> }

const STEPS = 30
const DAY = "2026-12-23"
const PEOPLE = ["ann", "ben"]
const DRAFTS = "offline_drafts"
// A page asks once a minute who is signed in. That is how long it can show somebody else when nothing tells it earlier.
const NOTICES_WITHIN = 61_000

type App = typeof import("./savers") & typeof import("./currentUser") & typeof import("./signOut") & typeof import("./deleteAccount") & typeof import("./sendAs")
type View = "diary" | "signIn" | "nothing"
type Listener = (event: object) => void

/** A loaded document. `signInPage`: the page at /login. `error`: the browser's own page. */
type Page = {
  name: string
  kind: "diary" | "signInPage" | "error"
  app: App
  alive: boolean
  /** Set while the browser keeps the page for the Back button, or a question of the browser holds it: what waits until that is over. */
  frozen: (() => void)[] | null
  listeners: Map<string, Listener[]>
  view: View
  covered: boolean
  /** For whom the app started what it shows. */
  person: Person
  route: "editor" | "history"
  editor: { text: string; ready: boolean; owner: string | null; day: OpenDay } | null
  /** Whose saved words History shows. */
  history: string | null
  mounted: number
  stop: () => void
  /** Who is signed in, as far as this page was told: by the server, or by another tab. */
  told: string | null | undefined
  toldCount: number
  /** True while no answer about who is signed in has come since History was loaded, by whoever was. */
  historyIsNews: boolean
  /** Changes of the storage it has not heard of yet. */
  unheard: number
  /** Since when it shows somebody who is not signed in, while the server could tell it. */
  staleSince: number | null
  /** Who could be read on it when its person asked to delete the account. */
  deletes: string | null
}
type Tab = { page: Page; back: Page[] }

// Copies of the modules, made ahead because importing takes real time and pages open in simulated time.
const copies: App[] = []
async function makeCopies() {
  while (copies.length < 12) {
    vi.resetModules()
    copies.push({ ...(await import("./currentUser")), ...(await import("./savers")), ...(await import("./signOut")), ...(await import("./deleteAccount")), ...(await import("./sendAs")) } as App)
  }
}

export async function simulateTabs(seed: number, setup: TabSetup): Promise<TabOutcome> {
  const { random, pick } = createRandom(seed)
  const problems: string[] = []
  const trace: string[] = []
  const steps: Record<string, number> = {}
  const current = new AsyncLocalStorage<Page>()
  const clock = createClock(() => check())
  await makeCopies()
  const log = (line: string) => void trace.push(`${(clock.now() / 1000).toFixed(2)}s ${line}`)
  const problem = (line: string) => {
    if (problems.some((p) => p === line)) return
    problems.push(line)
    log(`PROBLEM ${line}`)
  }

  // ── The server ──────────────────────────────────────────────────────────────
  const accounts = new Map<string, { epoch: number; content: string; version: number }>()
  const idOf: Record<string, string> = {}
  const deleted = new Set<string>()
  /** Deleted accounts whose page lived to see the answer. Otherwise this looks like any session that is over. */
  const known = new Set<string>()
  /** Who wrote each word. */
  const words = new Map<string, string>()
  const wordsIn = (html: string): string[] => html.match(/\b(start|w)\d+x\b/g) ?? []
  const server = { online: true, savesFail: false, false401: 0 }
  let registered = 0
  function register(person: string) {
    const id = `${person}-${++registered}`
    const word = `start${registered}x`
    idOf[person] = id
    words.set(word, id)
    accounts.set(id, { epoch: 0, content: `<p>${word}</p>`, version: 1 })
    return id
  }

  // ── The browser ─────────────────────────────────────────────────────────────
  type Cookie = { id: string; epoch: number }
  const browser = { storage: new Map<string, string>(), refuses: setup.refuses, cookie: null as Cookie | null }
  const tabs: Tab[] = []
  let pages = 0
  const signedIn = () => (browser.cookie && accounts.get(browser.cookie.id)?.epoch === browser.cookie.epoch ? browser.cookie.id : null)

  function later(run: () => void, ms: number, repeat: boolean) {
    const page = current.getStore()
    const inPage = () => {
      if (!page) return run()
      if (!page.alive) return
      if (page.frozen) return void (repeat || page.frozen.push(run))
      current.run(page, run)
    }
    return repeat ? clock.globals.setInterval(inPage, ms) : clock.globals.setTimeout(inPage, ms)
  }
  const elsewhere = (run: () => void, ms: number) => current.exit(() => later(run, ms, false))
  const here = () => {
    const page = current.getStore()
    if (!page) throw new Error("outside a page")
    return page
  }
  const fire = (page: Page, name: string, event: object = {}) => {
    const run = () => [...(page.listeners.get(name) ?? [])].forEach((run) => run(event))
    if (page.frozen) page.frozen.push(run)
    else current.run(page, run)
  }
  function thaw(page: Page, first: () => void = () => {}) {
    const waited = page.frozen!
    page.frozen = null
    for (const run of [first, ...waited]) current.run(page, run)
  }

  function stored(key: string, value: string | null) {
    const from = here()
    if (!from.alive) throw new Error("SecurityError")
    const old = browser.storage.get(key) ?? null
    if (old === value) return
    if (value === null) browser.storage.delete(key)
    else {
      if (browser.refuses === "everything" || (browser.refuses === "drafts" && key.startsWith(DRAFTS))) throw new Error("QuotaExceededError")
      browser.storage.set(key, value)
    }
    for (const { page, back } of tabs) {
      for (const other of [page, ...back]) {
        if (other === from || !other.alive) continue
        other.unheard++
        current.run(other, () => later(() => {
          other.unheard--
          // It may have signed somebody in itself since this was written, and it reads what is there now.
          if (key === "diary_user" || (key === "diary_signed_out" && value !== null)) tell(other, browser.storage.get("diary_user") ?? null)
          fire(other, "storage", { key, newValue: value })
        }, 1, false))
      }
    }
  }

  function tell(page: Page, id: string | null) {
    page.told = id
    page.toldCount++
    page.historyIsNews = false
  }

  async function fetchInPage(url: string, init: RequestInit = {}) {
    const page = here()
    const { cookie } = browser
    const told = page.toldCount
    const { online } = server
    const there = online ? 5 + random() * 150 : 1
    let result: { status: number; body: object } | null = null
    if (online) {
      elsewhere(() => {
        result = answer(url, init, cookie)
        const { gone } = result.body as { gone?: string }
        if (gone && gone !== page.deletes) problem(`${page.name}, which showed ${page.deletes ?? "nobody"}, deleted the account of ${gone}`)
      }, there)
      elsewhere(() => result && setCookie(url, result), there + 5)
    }
    await new Promise<void>((done) => setTimeout(done, there + 6))
    const { status, body } = (result as { status: number; body: { id?: string } } | null) ?? { status: 0, body: {} }
    if (status === 0) throw new TypeError("fetch failed")
    // A page that asks for its own purposes tells nobody.
    if (url === "/api/users/me" && init.cache === "no-store" && page.toldCount === told && (status === 200 || status === 401)) {
      page.told = body.id ?? null
      page.historyIsNews = false
    }
    if (init.method === "DELETE" && status === 200) tell(page, null)
    return { status, ok: status === 200, json: async () => body }
  }

  let cookieChanged = -1
  function setCookie(url: string, { status, body }: { status: number; body: object }) {
    if (status !== 200) return
    if (url !== "/api/users/me" || "gone" in body) cookieChanged = clock.now()
    if (url === "/api/auth/login") browser.cookie = (body as { cookie: Cookie }).cookie
    if (url.startsWith("/api/auth/logout") || "gone" in body) browser.cookie = null
  }

  function answer(address: string, init: RequestInit, cookie: Cookie | null): { status: number; body: object } {
    const [url, query] = address.split("?")
    if (url === "/api/auth/login") {
      const { person } = JSON.parse(init.body as string)
      const id = accounts.has(idOf[person]) ? idOf[person] : register(person)
      return { status: 200, body: { userId: id, cookie: { id, epoch: accounts.get(id)!.epoch } } }
    }
    if (url === "/api/auth/logout") return { status: 200, body: {} }
    const account = cookie ? accounts.get(cookie.id) : undefined
    const falsely = url === "/api/users/me" && init.method !== "DELETE" && server.false401 > 0 && server.false401-- > 0
    if (falsely || !cookie || !account || account.epoch !== cookie.epoch) return { status: 401, body: {} }
    if (url === "/api/auth/logout-all") {
      account.epoch++
      return { status: 200, body: {} }
    }
    const named = new Headers(init.headers).get("X-Diary-User")
    if (named !== null && named !== cookie.id) return { status: 401, body: {} }
    if (url === "/api/users/me") {
      if (init.method !== "DELETE") return { status: 200, body: { id: cookie.id } }
      // Pages from before do not say whose account they show.
      const shown = new URLSearchParams(query).get("user_id")
      if (shown !== null && shown !== cookie.id) return { status: 401, body: {} }
      accounts.delete(cookie.id)
      deleted.add(cookie.id)
      return { status: 200, body: { gone: cookie.id } }
    }
    if (url === "/api/users/import") {
      const { author } = JSON.parse(init.body as string)
      if (author !== cookie.id) problem(`the archive of ${author} was added to the diary of ${cookie.id}`)
      return { status: 200, body: {} }
    }
    if (url === "/api/entries/versioned") {
      const { content, base_version, user_id } = JSON.parse(init.body as string)
      if (server.savesFail) return { status: 500, body: {} }
      if (user_id && user_id !== cookie.id) return { status: 401, body: {} }
      if (account.version !== base_version) return { status: 409, body: { detail: { code: "stale_entry", id: "e", version: account.version, content: account.content } } }
      if (account.content !== content) Object.assign(account, { content, version: account.version + 1 })
      return { status: 200, body: { id: "e", version: account.version } }
    }
    return { status: 200, body: { id: "e", content: account.content, version: account.version, user_id: cookie.id } }
  }

  // ── What the dashboard layout and the routes do ─────────────────────────────
  function mount(page: Page) {
    const turn = ++page.mounted
    if (page.route === "history") {
      void page.app.sendAs(page.person)("/api/entries/history").then(async (res) => {
        const { user_id } = (await res.json()) as { user_id?: string }
        if (page.mounted === turn) Object.assign(page, { history: user_id ?? null, historyIsNews: true })
      }, () => {})
      return
    }
    const editor = { text: "<p></p>", ready: false, owner: null } as NonNullable<Page["editor"]>
    page.editor = editor
    editor.day = page.app.savers.open(DAY, {
      getContent: () => editor.text,
      showText: (html) => void (editor.text = html || "<p></p>"),
      onOtherDays: () => {},
      onEvent: (event) => {
        if (event.status !== "opened") return
        editor.ready = true
        editor.owner = page.app.rememberedUser()
      },
    })
  }
  function unmount(page: Page) {
    page.mounted++
    page.history = null
    const { editor } = page
    page.editor = null
    editor?.day.close()
  }
  function openDiary(page: Page, cameBack: boolean) {
    page.kind = "diary"
    page.view = "diary"
    page.covered = false
    page.person = { id: page.app.rememberedUser() }
    mount(page)
    page.app.savers.start()
    page.stop = page.app.savers.watch({
      cover: () => void (page.covered = true),
      uncover: () => void (page.covered = false),
      show: (view, person) => {
        log(`  ${page.name} shows ${view} in the same window`)
        unmount(page)
        page.view = view
        page.person = person
        page.covered = false
        if (view === "diary") mount(page)
      },
      load: () => {
        page.covered = true
        const tab = tabOf(page)
        elsewhere(() => tab.page === page && load(tab, "/login", "the app"), 1)
      },
    }, { cameBack, person: page.person })
  }
  const tabOf = (page: Page) => tabs.find((tab) => tab.page === page) ?? ({ page, back: [] } as Tab)

  /** True when the browser would ask whether to leave. People then stay; the app must never bring it up. */
  function isHeld(page: Page, by: string): boolean {
    let held = false
    fire(page, "beforeunload", { preventDefault: () => (held = true) })
    if (held) log(`  ${page.name}: the browser asks before ${by} leaves`)
    if (held && by === "the app") problem(`${page.name}: the app loads the window while text exists only there`)
    return held
  }

  function newPage(kind: Page["kind"]): Page {
    const app = copies.pop()
    if (!app) throw new Error("too many pages at once")
    return {
      name: `page ${++pages}`, kind, app, alive: true, frozen: null, listeners: new Map(), view: "diary", covered: false, person: { id: null }, route: "editor",
      editor: null, history: null, mounted: 0, stop: () => {}, told: undefined, toldCount: 0, historyIsNews: false, unheard: 0,
      staleSince: null, deletes: null,
    }
  }

  /** Loads an address in place of the page, as the middleware and the service worker answer it. */
  function load(tab: Tab, path: "/" | "/login", by: string, { cameBack = false, route = "editor" as Page["route"] } = {}) {
    const old = tab.page
    // The browser loads nothing while one of its questions is open.
    if (old.frozen) return void old.frozen.push(() => load(tab, path, by, { cameBack, route }))
    if (isHeld(old, by)) return
    fire(old, "pagehide", { persisted: false })
    if (setup.pageMemory && old.kind !== "error" && !cameBack) {
      old.frozen = []
      tab.back.push(old)
    } else {
      old.alive = false
    }
    // Only a session whose signature is wrong is known here; an ended one is found by asking.
    let kind: Page["kind"] = server.online ? (browser.cookie ? "diary" : "signInPage") : path === "/" ? "diary" : "error"
    if (server.online && path === "/login" && browser.cookie && answer("/api/users/me", {}, browser.cookie).status === 401) kind = "signInPage"
    const next = newPage(kind)
    next.route = route
    tab.page = next
    log(`  ${old.name} is followed by ${next.name}, ${kind}`)
    if (kind === "diary") current.run(next, () => openDiary(next, cameBack))
  }

  // ── What must always hold ───────────────────────────────────────────────────
  function visible(page: Page): string[] {
    if (!page.alive || page.frozen || page.kind !== "diary" || page.covered || page.view !== "diary") return []
    const shown = page.editor ? wordsIn(page.editor.text).map((word) => words.get(word)!) : []
    return [...new Set([...shown, ...(page.history ? [page.history] : [])])]
  }
  // Reading every text after every timer takes long, so only what changed is read again.
  const seen = new Map<string, string>()
  function readChanged(place: string, html: string, found: (word: string, author: string) => void) {
    if (seen.get(place) === html) return
    seen.set(place, html)
    for (const word of wordsIn(html)) found(word, words.get(word)!)
  }
  function check() {
    for (const { page } of tabs) {
      // The page hears the answer that changed the cookie a moment after the browser.
      if (clock.now() - cookieChanged < 2) break
      const stale = server.online && visible(page).find((author) => author !== signedIn())
      page.staleSince = stale ? page.staleSince ?? clock.now() : null
      if (stale && clock.now() - page.staleSince! > NOTICES_WITHIN) problem(`${page.name} still shows ${stale} a minute after ${signedIn() ?? "nobody"} is signed in`)
      if (page.told === undefined || page.unheard > 0) continue
      for (const author of visible(page)) {
        // Where nothing can be stored, a tab hears of another person only when it asks, once a minute.
        if (author === page.history && page.historyIsNews) continue
        if (author !== page.told && author !== signedIn()) problem(`${page.name} shows ${author} although it was told that ${page.told ?? "nobody"} is signed in`)
      }
    }
    for (const [key, value] of browser.storage) {
      if (!key.startsWith(DRAFTS)) continue
      const owner = key.slice(DRAFTS.length + 1)
      readChanged(key, value, (word, author) => author !== owner && problem(`${word} of ${author} is stored for ${owner || "nobody"}`))
    }
    for (const [id, { content }] of accounts) {
      readChanged(id, content, (word, author) => author !== id && problem(`${word} of ${author} is in the diary of ${id}`))
    }
  }

  // ── What people do ──────────────────────────────────────────────────────────
  const canRead = ({ page }: Tab) => page.kind === "diary" && page.view === "diary" && !page.covered
  const canSignIn = ({ page }: Tab) => page.kind === "signInPage" || (page.kind === "diary" && page.view === "signIn" && !page.covered)

  /** The sign-in form, on its own page or in place of the diary. */
  async function signIn({ page }: Tab, person: string) {
    const res = await fetchInPage("/api/auth/login", { method: "POST", body: JSON.stringify({ person }) }).catch(() => null)
    if (!res) return
    const { userId } = (await res.json()) as unknown as { userId: string }
    const done = page.app.rememberUser(userId)
    tell(page, userId)
    await done
    if (page.kind === "signInPage") openDiary(page, false)
    else page.app.savers.check()
  }
  const onScreen = (page: Page) => visible(page)[0] ?? page.app.rememberedUser()
  async function deleteAccount({ page }: Tab) {
    page.deletes = onScreen(page)
    // The browser's own questions hold the page, which hears nothing of the other tabs until they are answered.
    page.frozen = []
    await new Promise<void>((answered) => elsewhere(() => thaw(page, () => {
      const { id } = page.person
      // A browser that stores nothing at all cannot tell its other tabs.
      void page.app.deleteAccount(page.person).then((done) => void (done && id && browser.refuses !== "everything" && known.add(id)))
      answered()
    }), pick([0, 300, 5000, 20_000])))
  }
  async function importArchive({ page }: Tab) {
    const author = onScreen(page)
    const send = page.app.sendAs(page.person)
    await new Promise<void>((read) => setTimeout(read, pick([0, 5, 100, 2000])))
    if (author !== null) await send("/api/users/import", { method: "POST", body: JSON.stringify({ author }) })
  }
  const go = (page: Page, route: Page["route"]) => {
    unmount(page)
    page.route = route
    mount(page)
  }

  let signingIn: Page | null = null
  type Step = { name: string; weight: number; can: (tab: Tab) => boolean; run: (tab: Tab) => unknown }
  const STEP_LIST: Step[] = [
    { name: "type", weight: 30, can: (t) => canRead(t) && !!t.page.editor?.ready && t.page.editor.owner !== null, run: ({ page }) => {
      const editor = page.editor!
      const word = `w${words.size + 1}x`
      words.set(word, editor.owner!)
      editor.text = editor.text === "<p></p>" ? `<p>${word}</p>` : editor.text.replace(/<\/p>$/, ` ${word}</p>`)
      log(`  ${editor.owner} writes ${word}`)
      editor.day.saver()!.changed()
    } },
    { name: "save", weight: 8, can: (t) => canRead(t) && !!t.page.editor?.ready, run: ({ page }) => void page.editor!.day.saver()!.flush() },
    { name: "open the other page", weight: 12, can: canRead, run: ({ page }) => go(page, page.route === "editor" ? "history" : "editor") },
    { name: "sign out", weight: 7, can: canRead, run: ({ page }) => void page.app.signOut({ everywhere: random() < 0.3, confirm: () => true }).then((result) => {
      if (result === "signed_out") tell(page, null)
    }) },
    { name: "sign in", weight: 30, can: (tab) => canSignIn(tab) && !signingIn?.alive, run: (tab) => {
      // One pair of hands: nobody signs in while somebody else is doing so.
      signingIn = tab.page
      void signIn(tab, pick(PEOPLE)).finally(() => (signingIn = null))
    } },
    { name: "false 401", weight: 5, can: () => true, run: ({ page }) => {
      server.false401 = 1
      fire(page, "online")
    } },
    { name: "session ended elsewhere", weight: 4, can: () => browser.cookie !== null, run: () => {
      const account = accounts.get(browser.cookie!.id)
      if (account) account.epoch++
    } },
    { name: "Back", weight: 12, can: () => true, run: (tab) => {
      const { page } = tab
      const before = tab.back.at(-1)
      if (!before) {
        // Within the app. Without a network Next.js can end up loading the address instead.
        if (page.kind !== "diary") return
        if (!server.online && random() < 0.5) return load(tab, "/", "the person")
        if (page.view === "diary") go(page, page.route === "editor" ? "history" : "editor")
        return
      }
      if (random() < 0.4) return load(tab, "/", "the person", { cameBack: true, route: before.route })
      if (isHeld(page, "the person")) return
      fire(page, "pagehide", { persisted: false })
      page.alive = false
      tab.back.pop()
      tab.page = before
      log(`  ${before.name} is shown again`)
      thaw(before)
      fire(before, "pageshow", { persisted: true })
    } },
    { name: "reload", weight: 6, can: () => true, run: (tab) => load(tab, tab.page.kind === "signInPage" ? "/login" : "/", "the person", { route: tab.page.route }) },
    { name: "update", weight: 5, can: () => true, run: () => {
      for (const tab of tabs) {
        const { page } = tab
        if (page.kind !== "error") current.run(page, () => void page.app.savers.whenSafe(() => tab.page === page && load(tab, "/", "the app", { route: page.route })))
      }
    } },
    { name: "import", weight: 6, can: canRead, run: (tab) => void importArchive(tab).catch(() => {}) },
    { name: "delete account", weight: 2, can: canRead, run: (tab) => void deleteAccount(tab) },
    { name: "network", weight: setup.offline ? 8 : 0, can: () => true, run: () => {
      server.online = !server.online
      if (server.online) tabs.forEach(({ page }) => fire(page, "online"))
    } },
    { name: "saves", weight: 8, can: () => true, run: () => void (server.savesFail = !server.savesFail) },
    { name: "look at the tab", weight: 4, can: () => true, run: ({ page }) => fire(page, "visibilitychange") },
  ]

  async function step(only?: string, on?: Tab) {
    const tab = on ?? pick(tabs)
    if (tab.page.frozen) return advance(300)
    const possible = STEP_LIST.filter((s) => s.weight > 0 && s.can(tab) && (!only || s.name === only))
    let at = random() * possible.reduce((sum, s) => sum + s.weight, 0)
    const chosen = possible.find((s) => (at -= s.weight) < 0)
    if (!chosen) return
    steps[chosen.name] = (steps[chosen.name] ?? 0) + 1
    log(`${tab.page.name}: ${chosen.name}`)
    current.run(tab.page, () => chosen.run(tab))
    await advance(pick([0, 1, 60, 300, 300, 2000, 2000, 5000, 25_000]))
  }
  async function advance(ms: number) {
    await makeCopies()
    await clock.advance(ms)
    check()
  }

  /** Everything works again and everybody signs in, wherever that is possible. */
  async function recover() {
    log("everything works again")
    Object.assign(server, { online: true, savesFail: false, false401: 0 })
    browser.refuses = "nothing"
    await advance(20_000) // every question is answered by then
    tabs.forEach(({ page }) => fire(page, "online"))
    await advance(70_000)
    for (const person of PEOPLE) {
      const reads = () => tabs.some((tab) => canRead(tab) && tab.page.told === idOf[person])
      for (let tries = 0; tries < 10 && !reads(); tries++) {
        const form = tabs.find(canSignIn)
        if (signedIn() === idOf[person]) tabs.filter((tab) => !canRead(tab)).forEach((tab) => load(tab, "/", "the person"))
        else if (form) await current.run(form.page, async () => void signIn(form, person))
        else if (tabs.some(canRead)) await step("sign out", tabs.find(canRead))
        else tabs.forEach((tab) => load(tab, "/", "the person"))
        await advance(5000)
      }
      // A draft of a tab that is gone waits for the day to be opened again.
      for (const tab of tabs.filter(canRead)) {
        load(tab, "/", "the person")
        await advance(5000)
      }
      await advance(70_000)
      if (!reads()) problem(`${person} cannot sign in any more`)
    }
  }

  const globals = {
    setTimeout: (run: () => void, ms = 0) => later(run, ms, false),
    setInterval: (run: () => void, ms: number) => later(run, ms, true),
    clearTimeout: clock.globals.clearTimeout,
    clearInterval: clock.globals.clearInterval,
    window: { addEventListener: (name: string, run: Listener) => void here().listeners.set(name, [...(here().listeners.get(name) ?? []), run]) },
    document: { addEventListener: (name: string, run: Listener) => void here().listeners.set(name, [...(here().listeners.get(name) ?? []), run]), visibilityState: "visible" },
    localStorage: { getItem: (key: string) => browser.storage.get(key) ?? null, setItem: (key: string, value: string) => stored(key, value), removeItem: (key: string) => stored(key, null) },
    fetch: fetchInPage,
  }
  const originals = Object.fromEntries(Object.keys(globals).map((key) => [key, Object.getOwnPropertyDescriptor(globalThis, key)]))
  for (const [key, value] of Object.entries(globals)) Object.defineProperty(globalThis, key, { value, configurable: true, writable: true })
  try {
    await makeCopies()
    PEOPLE.forEach(register)
    for (let i = 0; i < setup.tabs; i++) tabs.push({ page: newPage("signInPage"), back: [] })
    // One tab may keep the sign-in page, from which somebody can sign in over the others.
    await current.run(tabs[0].page, async () => void signIn(tabs[0], "ann"))
    await advance(1000)
    if (random() < 0.7) load(tabs[1], "/", "the person")
    await advance(1000)
    for (let i = 0; i < STEPS && problems.length === 0; i++) await step()
    if (problems.length === 0) await recover()
  } finally {
    for (const { page, back } of tabs) for (const p of [page, ...back]) p.alive = false
    for (const [key, original] of Object.entries(originals)) {
      if (original) Object.defineProperty(globalThis, key, original)
      else Reflect.deleteProperty(globalThis, key)
    }
  }
  if (problems.length === 0) {
    for (const [word, author] of words) if (!deleted.has(author) && !wordsIn(accounts.get(author)!.content).includes(word)) problem(`${word} of ${author} is lost`)
    for (const id of known) if (browser.storage.has(`${DRAFTS}:${id}`)) problem(`text of the deleted ${id} is still stored`)
  }
  return { problems, trace, words: words.size, steps }
}
