/**
 * Plays random sequences of typing, leaving, reloading, losing the network and signing in
 * against the real savers, and reports every word that did not end up where it belongs.
 *
 * Time is simulated, so minutes pass in milliseconds. The same seed always plays the same
 * sequence, as long as the code asks for the same things in the same order.
 */
import { identifyUser, rememberedUser, rememberUser, USER_KEY } from "./currentUser"
import { draftsOf, readDrafts } from "./drafts"
import { loadEntry } from "./loadEntry"
import { saveEntry } from "./saveEntry"
import { createSavers, type DayPage, type OpenDay } from "./savers"
import { signOut } from "./signOut"

export type Setup = {
  devices?: number
  tabsPerDevice?: number
  /** Also edits in the middle of the text, not only at its end. */
  middle?: boolean
  /** The browser sometimes refuses to store anything. */
  refuse?: boolean
  /** Two people sign in and out on the same device. */
  accounts?: boolean
  /** They also use the sign-out button. */
  signOut?: boolean
  /** The days have no entry yet. */
  empty?: boolean
  /** The server is from before entries had versions until everything works again, or changes places with one. */
  olderServer?: "always" | "sometimes"
  /**
   * While the older server runs, the same person also writes on a page from before. Each change of
   * server then takes a while, as it does in reality, so no request sent before it arrives after it.
   */
  olderPage?: boolean
}

export type Outcome = {
  /** Words that are in no entry of the person who wrote them. */
  lost: string[]
  /**
   * Words from the page from before, replaced by the first save after the server changed back. That save
   * was sent as its page was left, so it did not compare the day first. The app accepts this loss.
   */
  lostOnLeaving: string[]
  /** Words, or the text the day began with, that are there more than once. */
  repeated: string[]
  /** Words that are in someone else's diary. */
  leaked: string[]
  /** Saves of these pages that the older server carried out. */
  replaced: string[]
  /** People and days with a draft that was never cleared. */
  drafts: string[]
  words: number
  /** What happened, for finding out why. */
  trace: string[]
}

const STEPS = 25
const DAYS = ["2026-12-22", "2026-12-23"]
const PAUSES_MS = [50, 400, 1600, 1600, 3000, 8000, 21000]
const EMPTY_PAGE = "<p></p>"

type Network = "ok" | "slow" | "lost" | "down" | "hang"
/** `person` is whose diary it shows: the last one who signed in, also after the session ended. */
type Device = { name: string; storage: Map<string, string>; full: boolean; network: Network; signedIn: string | null; person: string }
type OpenPage = { day: string; text: string; ready: boolean; owner: string; view: OpenDay }
type Tab = {
  name: string
  device: Device
  alive: boolean
  page: OpenPage | null
  covered: boolean
  /** The app has left the diary in this tab. */
  left: boolean
  savers: ReturnType<typeof createSavers>
  /** What the login page does. */
  signIn: (user: string) => void
  /** What the sign-out button does. */
  signOut: () => Promise<unknown>
  /** Calls the listeners the app added to the window and the document. */
  fire: (event: string, details?: object) => void
}

/** Runs timers in order without waiting for them, and `check` after each. */
export function createClock(check: () => void = () => {}) {
  type Timer = { id: number; at: number; order: number; every?: number; run: () => void }
  const nextTurn = setImmediate
  const settle = () => new Promise<void>((done) => nextTurn(() => done()))
  let timers: Timer[] = []
  let now = 0
  let count = 0

  function add(run: () => void, ms = 0, every?: number) {
    const id = ++count
    timers.push({ id, at: now + ms, order: id, every, run })
    return id
  }
  const clear = (id: number) => void (timers = timers.filter((timer) => timer.id !== id))

  return {
    now: () => now,
    wait: (ms: number) => new Promise<void>((done) => add(done, ms)),
    /** The browser's timer functions, on this clock. */
    globals: {
      setTimeout: (run: () => void, ms?: number) => add(run, ms),
      setInterval: (run: () => void, ms: number) => add(run, ms, ms),
      clearTimeout: clear,
      clearInterval: clear,
    },
    async advance(ms: number) {
      const end = now + ms
      await settle()
      for (;;) {
        let next: Timer | undefined
        for (const timer of timers) {
          if (timer.at > end) continue
          if (!next || timer.at < next.at || (timer.at === next.at && timer.order < next.order)) next = timer
        }
        if (!next) break
        now = Math.max(now, next.at)
        if (next.every) {
          next.at = now + next.every
          next.order = ++count
        } else {
          clear(next.id)
        }
        next.run()
        await settle()
        check()
      }
      now = end
      await settle()
    },
  }
}

/** Mulberry32: small, fast and the same everywhere. */
export function createRandom(seed: number) {
  let state = seed | 0
  const random = () => {
    state = (state + 0x6d2b79f5) | 0
    let t = Math.imul(state ^ (state >>> 15), 1 | state)
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
  const pick = <T>(items: T[]): T => items[Math.floor(random() * items.length)]
  return { random, pick }
}

type Answer = { status: number; body: object }

/**
 * The server's rules for a day: a save on an old version is answered with the current text.
 * While it is `old`, it has no address for such saves, replaces a day without asking, leaves
 * the version as it was and names none in its answers.
 */
function createServer(log: (line: string) => void) {
  const entries = new Map<string, { content: string; version: number }>()
  const replaced: string[] = []
  const lostOnLeaving = new Set<string>()
  const server = {
    entries,
    replaced,
    lostOnLeaving,
    /** Words written on the page from before since the new server last saved the day. */
    unnoticed: new Map<string, string[]>(),
    old: false,
    up: true,
    answer(user: string | null, url: string, init: RequestInit = {}): Answer | null {
      if (!server.up) return null
      const { pathname, searchParams } = new URL(url, "http://diary")
      const isSave = init.method === "POST"
      if (isSave && server.old && pathname !== "/api/entries") return { status: 405, body: { detail: "Method Not Allowed" } }
      if (!user) return { status: 401, body: {} }
      if (!isSave) {
        const id = `${user} ${searchParams.get("date")}`
        const { version = 0, content = "" } = entries.get(id) ?? {}
        return { status: 200, body: { id: version ? id : null, content, ...(server.old ? {} : { version }) } }
      }

      const { date, content, base_version, user_id } = JSON.parse(init.body as string)
      const id = `${user} ${date}`
      const entry = entries.get(id)
      if (server.old) {
        entries.set(id, { content, version: entry?.version ?? 1 })
        replaced.push(`${id}: ${content}`)
        return { status: 200, body: { success: true, id } }
      }
      if (user_id && user_id !== user) return { status: 401, body: {} }
      if (entry && entry.version !== base_version) return { status: 409, body: { detail: { code: "stale_entry", id, ...entry } } }
      const version = !entry ? 1 : entry.content === content ? entry.version : entry.version + 1
      entries.set(id, { content, version })
      log(`    server: ${id} version ${version}: ${content}`)
      const gone = (server.unnoticed.get(id) ?? []).filter((word) => times(content, word) === 0)
      if (init.keepalive) for (const word of gone) lostOnLeaving.add(word)
      server.unnoticed.delete(id)
      return { status: 200, body: { success: true, id, version } }
    },
  }
  return server
}

const times = (html: string, word: string) => html.split(new RegExp(`\\b${word}\\b`)).length - 1

export async function simulate(seed: number, setup: Setup = {}): Promise<Outcome> {
  const { random, pick } = createRandom(seed)
  const clock = createClock()
  const trace: string[] = []
  const log = (line: string) => void trace.push(`${(clock.now() / 1000).toFixed(1)}s ${line}`)
  const server = createServer(log)
  server.old = setup.olderServer === "always"
  const people = setup.accounts ? ["A", "B"] : ["A"]
  const written: { word: string; user: string; day: string }[] = []
  let tabCount = 0

  type Listener = (details?: object) => void
  const listeners: { current: Map<string, Listener> } = { current: new Map() }
  const target = { addEventListener: (name: string, run: Listener) => void listeners.current.set(name, run) }
  const page = { ...target, visibilityState: "visible" }
  const replaced = { ...clock.globals, window: target, document: page }
  const originals = Object.fromEntries(Object.keys(replaced).map((key) => [key, Object.getOwnPropertyDescriptor(globalThis, key)]))
  for (const [key, value] of Object.entries(replaced)) {
    Object.defineProperty(globalThis, key, { value, configurable: true, writable: true })
  }

  /** Carries out a request the way the device's network does. `limit` is when the browser gives up. */
  async function request<T>(tab: Tab, run: () => T, failure: T, limit: number): Promise<T> {
    let arrives = true
    let isAnswered = true
    let there = 20
    let back = 20
    const { network } = tab.device
    if (network === "down") {
      arrives = isAnswered = false
      back = 50
    } else if (network === "slow") {
      there = 200 + random() * 6000
      back = 200 + random() * 6000
    } else if (network === "lost") {
      isAnswered = false
      there = 100 + random() * 2000
      back = 300 + random() * 3000
    } else if (network === "hang") {
      there = random() * 25000
      back = 25000
      arrives = random() < 0.5
      isAnswered = false
    }

    let answer = failure
    const arrival = arrives ? clock.wait(there).then(() => void (answer = run())) : null
    if (isAnswered && there + back < limit) {
      await arrival
      await clock.wait(back)
    } else {
      await clock.wait(Math.min(limit, arrives ? Math.max(back, 50) : back))
      answer = failure
    }
    // A closed tab never hears the answer.
    if (!tab.alive) await new Promise(() => {})
    return answer
  }

  function openTab(device: Device): Tab {
    const store = {
      getItem: (key: string) => device.storage.get(key) ?? null,
      setItem: (key: string, value: string) => {
        if (!tab.alive || device.full) throw new Error("QuotaExceededError")
        device.storage.set(key, value)
      },
      removeItem: (key: string) => void (tab.alive && device.storage.delete(key)),
    }
    const askWhoIsSignedIn = (async () => {
      const nobody = setup.signOut ? "" : null
      const id = await request(tab, () => device.signedIn ?? nobody, null, 10_000)
      return { ok: !!id, status: id === nobody && setup.signOut ? 401 : undefined, json: async () => ({ id }) }
    }) as unknown as typeof fetch
    /** `limit` is the one the app sets with an AbortSignal, which knows only real time. */
    const fetchWithin = (limit: number) => (async (url: string, init?: RequestInit) => {
      const answer = await request(tab, () => server.answer(device.signedIn, url, init), null, limit)
      if (!answer) throw new TypeError("fetch failed")
      return { status: answer.status, ok: answer.status === 200, json: async () => answer.body }
    }) as unknown as typeof fetch
    const tab: Tab = {
      name: `${device.name} tab ${++tabCount}`,
      device,
      alive: true,
      page: null,
      covered: false,
      left: false,
      signIn: (user) => rememberUser(user, store),
      signOut: () => signOut({
        everywhere: false,
        confirm: () => true,
        store,
        sendUnsaved: () => tab.savers.sendAll(3000),
        leave: () => tab.savers.signedOut(),
        fetchImpl: (async () => {
          if (!(await request(tab, () => true, false, 20_000))) throw new TypeError("fetch failed")
          device.signedIn = null // the answer removes the cookie
          return { ok: true }
        }) as unknown as typeof fetch,
      }),
      fire: (event, details) => own.get(event)?.(details),
      savers: createSavers({
        store,
        remembered: () => rememberedUser(store),
        identify: () => identifyUser(askWhoIsSignedIn, store),
        save: (input) => saveEntry(input, fetchWithin(20_000)),
        load: (day) => loadEntry(day, fetchWithin(10_000)),
      }),
    }
    const own = (listeners.current = new Map())
    tab.savers.start()
    if (setup.signOut) {
      tab.savers.watch({
        cover: () => void (tab.covered = true),
        uncover: () => void (tab.covered = false),
        // Only for text that exists nowhere else, which this simulation does not combine with signing out.
        show: (view) => log(`  ${tab.name} shows ${view} in the same window`),
        load: () => {
          log(`  ${tab.name} leaves for the sign-in page`)
          tab.left = true
        },
      })
    }
    return tab
  }

  function openDay(tab: Tab, day: string) {
    log(`${tab.name} opens ${day}`)
    const shown = { day, text: EMPTY_PAGE, ready: false, owner: tab.device.person } as OpenPage
    tab.page = shown
    const view: DayPage = {
      getContent: () => shown.text,
      showText: (html) => void (shown.text = html || EMPTY_PAGE),
      onOtherDays: () => {},
      onEvent: (event) => {
        if (tab.page !== shown) return
        if (event.status === "opened") shown.ready = true
        log(`  ${tab.name}: ${event.status}${"stored" in event && !event.stored ? ", not stored" : ""}`)
      },
    }
    shown.view = tab.savers.open(day, view)
  }

  function leaveDay(tab: Tab) {
    if (!tab.page) return
    log(`${tab.name} leaves ${tab.page.day}: ${tab.page.text}`)
    tab.page.view.close()
    tab.page = null
  }

  function hide(tab: Tab, event: "pagehide" | "visibilitychange") {
    page.visibilityState = "hidden"
    tab.fire(event)
    page.visibilityState = "visible"
  }

  function reload(tab: Tab) {
    log(`${tab.name} is loaded again`)
    hide(tab, "pagehide")
    tab.alive = false
    const next = openTab(tab.device)
    tabs[tabs.indexOf(tab)] = next
    openDay(next, tab.page?.day ?? DAYS[1])
  }

  function write(tab: Tab, place: "end" | "paragraph" | "middle") {
    const shown = tab.page
    const saver = shown?.view.saver()
    if (!shown?.ready || !saver || tab.covered || tab.left) return
    const word = `w${written.length + 1}x`
    written.push({ word, user: shown.owner, day: shown.day })
    if (shown.text === EMPTY_PAGE) shown.text = `<p>${word}</p>`
    else if (place === "end") shown.text = shown.text.replace(/<\/p>$/, ` ${word}</p>`)
    else if (place === "paragraph") shown.text += `<p>${word}</p>`
    else {
      const parts = shown.text.split(" ")
      const at = Math.floor(random() * parts.length)
      if (at === 0) shown.text = shown.text.replace("<p>", `<p>${word} `)
      else shown.text = [...parts.slice(0, at), word, ...parts.slice(at)].join(" ")
    }
    log(`${tab.name} writes ${word}: ${shown.text}`)
    saver.changed()
  }

  /** Someone signs in on the login page, which has taken the place of the diary. */
  async function signIn(tab: Tab, user: string) {
    const onDevice = tabs.filter((other) => other.device === tab.device)
    onDevice.forEach(leaveDay)
    tab.device.signedIn = tab.device.person = user
    for (const other of onDevice) other.signIn(user)
    const { network } = tab.device
    tab.device.network = "ok"
    openDay(tab, DAYS[1])
    await clock.advance(300)
    tab.device.network = network
  }

  /** Someone presses sign out on the settings page. Every tab then shows the login page. */
  async function pressSignOut(tab: Tab) {
    leaveDay(tab)
    log(`${tab.name}: ${tab.device.person} signs out`)
    const done = tab.signOut()
    await clock.advance(25_000)
    if ((await done) !== "signed_out") return
    for (const other of tabs) if (other.device === tab.device && other !== tab) other.fire("storage", { key: USER_KEY, newValue: null })
    replaceLeft()
  }

  /** The tabs that left the diary show the sign-in page now. */
  function replaceLeft() {
    for (const tab of tabs.filter((t) => t.left)) {
      hide(tab, "pagehide")
      tab.alive = false
      tabs[tabs.indexOf(tab)] = openTab(tab.device)
    }
  }

  /** A page from before saves a day it has just loaded, so the older server only gets words added. */
  function writeOnOlderPage() {
    const word = `w${written.length + 1}x`
    const day = anyDay()
    const id = `A ${day}`
    const { content, version } = server.entries.get(id) ?? { content: "", version: 1 }
    written.push({ word, user: "A", day })
    server.entries.set(id, { content: `${content}<p>${word}</p>`, version })
    server.unnoticed.set(id, [...(server.unnoticed.get(id) ?? []), word])
    log(`a page from before writes ${word}: ${content}<p>${word}</p>`)
  }

  async function changeServer(old: boolean) {
    if (setup.olderPage) {
      server.up = false
      await clock.advance(30_000)
      server.up = true
    }
    server.old = old
    log(`the server is now ${old ? "from before entries had versions" : "the new one"}`)
  }

  const anyDay = () => (random() < 0.75 ? DAYS[1] : DAYS[0])

  async function step() {
    if (setup.olderServer === "sometimes" && random() < 0.15) await changeServer(!server.old)
    if (setup.olderPage && server.old && random() < 0.25) writeOnOlderPage()
    replaceLeft()
    const tab = pick(tabs)
    const { device } = tab
    // Without a session the diary does not open.
    if (setup.signOut && !device.storage.has(USER_KEY)) return signIn(tab, pick(people))
    if (setup.signOut && random() < 0.1) return pressSignOut(tab)
    const action = random()
    if (action < 0.45) {
      if (!tab.page) openDay(tab, anyDay())
      else write(tab, setup.middle && random() < 0.5 ? "middle" : random() < 0.4 ? "paragraph" : "end")
    } else if (action < 0.57) {
      leaveDay(tab)
    } else if (action < 0.67) {
      leaveDay(tab)
      openDay(tab, anyDay())
    } else if (action < 0.74) {
      // Text the browser refused to store is known to be lost by loading the page again.
      if (!setup.refuse) reload(tab)
    } else if (action < 0.8) {
      log(`${tab.name} is hidden and shown`)
      hide(tab, "visibilitychange")
      tab.fire("visibilitychange")
    } else if (action < 0.93) {
      device.network = pick<Network>(["ok", "ok", "slow", "slow", "lost", "down", "hang"])
      log(`${device.name} network: ${device.network}`)
    } else if (setup.refuse) {
      device.full = !device.full
      log(`${device.name} ${device.full ? "refuses to store anything" : "stores again"}`)
    } else if (setup.accounts) {
      const user = pick([null, "A", "B"])
      log(`${device.name}: ${user ? `${user} signs in` : "the session ends"}`)
      if (user) await signIn(tab, user)
      else device.signedIn = null
    }
    await clock.advance(pick(PAUSES_MS))
  }

  /** Everything works again, everybody signs in, and every tab opens every day. */
  async function recover() {
    log("everything works again")
    if (server.old) await changeServer(false)
    for (const device of devices) {
      device.network = "ok"
      device.full = false
    }
    for (const user of people) {
      for (const device of devices) {
        if (device.signedIn === user) continue
        const onDevice = tabs.filter((tab) => tab.device === device)
        onDevice.forEach(leaveDay)
        device.signedIn = device.person = user
        for (const tab of onDevice) tab.signIn(user)
      }
      await clock.advance(65_000)
      for (const tab of tabs) {
        for (const day of DAYS) {
          leaveDay(tab)
          openDay(tab, day)
          await clock.advance(5000)
        }
      }
      await clock.advance(45_000)
    }
  }

  const devices = Array.from({ length: setup.devices ?? 1 }, (_, i): Device => ({
    name: `device ${i + 1}`, storage: new Map(), full: false, network: "ok", signedIn: "A", person: "A",
  }))
  const tabs: Tab[] = []
  rememberUser(null)
  try {
    if (!setup.empty) {
      for (const user of people) {
        for (const day of DAYS) server.entries.set(`${user} ${day}`, { content: `<p>start${user} text.</p>`, version: 1 })
      }
    }
    for (const device of devices) {
      for (let i = 0; i < (setup.tabsPerDevice ?? 1); i++) tabs.push(openTab(device))
    }
    // Without this, text written before the server first answers belongs to whoever signs in next.
    if (setup.accounts) for (const tab of tabs) tab.signIn("A")
    for (let i = 0; i < STEPS; i++) await step()
    await recover()
  } finally {
    for (const tab of tabs) tab.alive = false
    for (const [key, original] of Object.entries(originals)) {
      if (original) Object.defineProperty(globalThis, key, original)
      else Reflect.deleteProperty(globalThis, key)
    }
  }

  const entryOf = (user: string, day: string) => server.entries.get(`${user} ${day}`)?.content ?? ""
  const expected = [...written]
  if (!setup.empty) for (const user of people) for (const day of DAYS) expected.push({ word: `start${user}`, user, day })
  const gone = expected.filter(({ word, user, day }) => times(entryOf(user, day), word) === 0)
  const label = ({ word, user, day }: { word: string; user: string; day: string }) => `${word} (${user} ${day})`
  return {
    lost: gone.filter(({ word }) => !server.lostOnLeaving.has(word)).map(label),
    lostOnLeaving: gone.filter(({ word }) => server.lostOnLeaving.has(word)).map(label),
    repeated: expected.filter(({ word, user, day }) => times(entryOf(user, day), word) > 1).map(label),
    leaked: expected
      .filter(({ word, user, day }) => people.some((other) => other !== user && times(entryOf(other, day), word) > 0))
      .map(label),
    replaced: server.replaced,
    drafts: devices.flatMap(({ name, storage }) =>
      [null, ...people].flatMap((user) =>
        Object.keys(readDrafts(draftsOf(() => user, {
          getItem: (key) => storage.get(key) ?? null, setItem: () => {}, removeItem: () => {},
        }))).map((day) => `${name}: ${user ?? "nobody"} ${day}`),
      ),
    ),
    words: written.length,
    trace,
  }
}
