import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { askWhileVisible, choiceView, createAISettings, currentConfig, currentEgress, reportNote, statusText } from "./aiSettings"
import { shown } from "./savedPreferences"

type Prefs = Record<string, unknown>
type Change = { set: Prefs; unset: string[] }

const SAVED = "Preferences updated successfully!"
const OPEN = "Your changes are not saved yet."
const FAILED = "Failed to update preferences."
const UNKNOWN = "No answer from the server. It is not known whether your changes were saved."

/** A server with one person's preferences. `patch` and `reads` say how its next answers go. */
function server(prefs: Prefs) {
  const s = { id: "u1", prefs, patch: "answered" as "answered" | "stored" | "lost" | "refused" | "bare", reads: true, sent: [] as Change[], held: null as Promise<void> | null }
  const answer = (body: unknown, status = 200) => ({ ok: status < 400, status, json: async () => body })
  const impl = (async (url: string, init?: RequestInit) => {
    const path = url.split("?")[0]
    if (init?.method === "PATCH") {
      const change = JSON.parse(init.body as string) as Change
      s.sent.push(change)
      if (s.held) await s.held
      if (s.patch === "refused") return answer({ detail: "no" }, 422)
      if (s.patch !== "lost") {
        s.prefs = { ...s.prefs, ...change.set }
        for (const key of change.unset) delete s.prefs[key]
      }
      if (s.patch === "bare") return answer({ success: true })
      if (s.patch !== "answered") throw new TypeError("fetch failed")
      return answer({ success: true, preferences: s.prefs })
    }
    if (!s.reads) throw new TypeError("fetch failed")
    if (path === "/api/users/me") return answer({ id: s.id, preferences: s.prefs })
    const local = s.prefs.ai_mode === "local"
    if (path === "/api/ai/egress") return answer({ all_local: local, flows: [{ id: "reflection", label: "R", host: local ? "llm" : "cloud", leaves: !local }] })
    if (path === "/api/ai/config") return answer({ host: local ? "llm" : "cloud", chat_model: "m", is_local: local, server_defaults: { use_local: false, fallback: true } })
    return answer({}, 404)
  }) as unknown as typeof fetch
  return { s, impl }
}

async function opened(prefs: Prefs = { ai_mode: "local" }) {
  const { s, impl } = server(prefs)
  const card = createAISettings(impl)
  await card.ask()
  return { s, card }
}
type Card = ReturnType<typeof createAISettings>
const mode = (card: Card) => shown(card.getState().prefs)?.ai_mode
const status = (card: Card) => choiceView(card.getState()).status
const text = (card: Card) => statusText(card.getState())?.text

describe("the AI settings", () => {
  it("shows a choice made elsewhere as soon as it is asked again", async () => {
    const { s, card } = await opened()
    s.prefs = { ai_mode: "cloud" }
    await card.ask()
    expect([mode(card), status(card), text(card)]).toEqual(["cloud", "saved", undefined])
    expect(currentEgress(card.getState())?.all_local).toBe(false)
  })

  it("keeps an edit when the same key was changed elsewhere, as not saved", async () => {
    const { s, card } = await opened({ ai_mode: "local", custom_persona_prompt: "" })
    card.edit("custom_persona_prompt", "mine")
    s.prefs = { ai_mode: "local", custom_persona_prompt: "theirs" }
    await card.ask()
    expect(shown(card.getState().prefs)?.custom_persona_prompt).toBe("mine")
    expect(text(card)).toBe(OPEN)
  })

  it("shows what the answer to a save says about the other keys", async () => {
    const { s, card } = await opened()
    card.edit("pause_ai", true)
    s.prefs = { ai_mode: "cloud" }
    await card.save()
    expect(s.sent).toEqual([{ set: { pause_ai: true }, unset: [] }])
    expect([mode(card), status(card), text(card)]).toEqual(["cloud", "saved", SAVED])
  })

  it("sends nothing when there is nothing to save, or nothing was loaded", async () => {
    const { s, card } = await opened()
    await card.save()
    expect(text(card)).toBeUndefined()
    const unread = server({ ai_mode: "cloud" })
    unread.s.reads = false
    const second = createAISettings(unread.impl)
    await second.ask()
    second.edit("ai_mode", "local")
    await second.save()
    expect([mode(second), status(second), second.getState().tried]).toEqual([undefined, "not loaded", true])
    expect([...s.sent, ...unread.s.sent]).toEqual([])
    unread.s.reads = true
    const retrying = second.retry()
    expect(second.getState().tried).toBe(false)
    await retrying
    expect([mode(second), status(second)]).toEqual(["cloud", "saved"])
  })

  it("reports a save that seemed to fail as saved when the server has it", async () => {
    for (const patch of ["stored", "bare"] as const) {
      const { s, card } = await opened()
      s.patch = patch
      card.edit("ai_mode", "cloud")
      await card.save()
      expect([status(card), text(card)]).toEqual(["saved", SAVED])
    }
  })

  it("reports a save that was refused", async () => {
    const { s, card } = await opened()
    s.patch = "refused"
    card.edit("ai_mode", "cloud")
    await card.save()
    expect([mode(card), status(card), text(card)]).toEqual(["cloud", "open", FAILED])
    card.forgetAttempt()
    expect(text(card)).toBe(OPEN)
  })

  it("leaves a lost save open to doubt until it asks again, because it may still take effect", async () => {
    for (const lands of [false, true]) {
      const { s, card } = await opened()
      s.patch = "lost"
      card.edit("ai_mode", "cloud")
      await card.save()
      card.forgetAttempt()
      expect([mode(card), status(card), text(card)]).toEqual(["cloud", "unknown", UNKNOWN])
      if (lands) s.prefs = { ai_mode: "cloud" }
      await card.ask()
      expect([mode(card), status(card), text(card)]).toEqual(["cloud", ...(lands ? ["saved", undefined] : ["open", OPEN])])
    }
  })

  it("does not know the outcome while nothing can be read back, and sends those keys again", async () => {
    const { s, card } = await opened()
    Object.assign(s, { patch: "stored", reads: false })
    card.edit("ai_mode", "cloud")
    await card.save()
    card.edit("ai_mode", "local")
    card.forgetAttempt()
    expect([status(card), text(card)]).toEqual(["unknown", UNKNOWN])
    expect(currentEgress(card.getState())).toBeNull()
    Object.assign(s, { patch: "answered", reads: true })
    await card.save()
    expect(s.sent[1]).toEqual({ set: { ai_mode: "local" }, unset: [] })
    expect([s.prefs.ai_mode, status(card), text(card)]).toEqual(["local", "saved", SAVED])
  })

  it("does not say saved for what was typed while the save was on its way", async () => {
    const { s, card } = await opened()
    let release = () => {}
    s.held = new Promise((resolve) => (release = resolve))
    card.edit("ai_mode", "cloud")
    const saving = card.save()
    expect([card.getState().saving, text(card), currentEgress(card.getState()), currentConfig(card.getState())]).toEqual([true, undefined, undefined, undefined])
    card.edit("ai_mode", "local")
    await card.ask()
    release()
    await saving
    expect([mode(card), status(card), text(card)]).toEqual(["local", "open", OPEN])
  })

  it("ignores an answer that was asked for before a save", async () => {
    const { s, impl } = server({ ai_mode: "local" })
    let release: (() => void) | null = null
    const slow = (async (url: string, init?: RequestInit) => {
      const answer = await impl(url, init)
      if (release === null && s.sent.length === 0 && loaded && !init?.method) await new Promise<void>((resolve) => (release = resolve))
      return answer
    }) as typeof fetch
    let loaded = false
    const card = createAISettings(slow)
    await card.ask()
    loaded = true
    const asking = card.ask()
    await vi.waitFor(() => expect(release).not.toBeNull())
    card.edit("ai_mode", "cloud")
    await card.save()
    release!()
    await asking
    expect([mode(card), status(card)]).toEqual(["cloud", "saved"])
    expect(currentEgress(card.getState())?.all_local).toBe(false)
  })

  it("keeps the report while it asks again, but not when the choice turns out to be another", async () => {
    const { s, card } = await opened()
    const reports: (boolean | undefined)[] = []
    const stop = card.subscribe(() => void reports.push(currentEgress(card.getState())?.all_local))
    await card.ask()
    expect(new Set(reports)).toEqual(new Set([true]))
    reports.length = 0
    s.prefs = { ai_mode: "cloud" }
    await card.ask()
    stop()
    expect(reports[0]).toBeUndefined()
    expect(reports.at(-1)).toBe(false)
  })

  it("drops everything about someone else who was signed in before, also when both chose the same", async () => {
    const { s, card } = await opened()
    card.edit("custom_persona_prompt", "mine")
    s.id = "u2"
    const seen: unknown[] = []
    card.subscribe(() => void seen.push([card.getState().userId, currentEgress(card.getState()), card.getState().config.last]))
    await card.ask()
    expect(seen[0]).toEqual(["u2", undefined, null])
    expect(shown(card.getState().prefs)).toEqual({ ai_mode: "local" })
    expect(currentEgress(card.getState())?.all_local).toBe(true)
  })

  it("does not tell the next person how the save of the one before ended", async () => {
    const { s, card } = await opened()
    card.edit("ai_mode", "cloud")
    Object.assign(s, { patch: "lost", id: "u2" })
    await card.save()
    expect([mode(card), text(card)]).toEqual(["local", undefined])
  })

  it("retires the report when only the fallback was changed elsewhere", async () => {
    const { s, card } = await opened()
    const reports: unknown[] = []
    s.prefs = { ai_mode: "local", local_llm_fallback: false }
    card.subscribe(() => void reports.push(currentEgress(card.getState())))
    await card.ask()
    expect(reports[0]).toBeUndefined()
    expect(reports.at(-1)).toBeTruthy()
  })

  it("does not call the choice saved while it cannot be read, until it can", async () => {
    const { s, card } = await opened()
    s.reads = false
    await card.ask()
    expect([mode(card), status(card), currentEgress(card.getState())]).toEqual(["local", "unchecked", null])
    s.reads = true
    await card.ask()
    expect(status(card)).toBe("saved")
  })
})

describe("reportNote", () => {
  const PENDING = "This is for your saved choice. Save to apply the new one."
  const DOUBT = "It is not known whether your new choice was saved, so this may change."

  it("says whether the report is for the choice on screen", async () => {
    const { s, card } = await opened()
    const note = () => reportNote(card.getState())
    expect(note()).toBeNull()
    card.edit("ai_mode", "cloud")
    expect(note()).toBe(PENDING)
    s.patch = "lost"
    const notes: unknown[] = []
    const stop = card.subscribe(() => void notes.push(card.getState().saving && note()))
    await card.save()
    stop()
    // Nothing is in doubt while the save is still on its way.
    expect(notes.filter(Boolean)).toEqual([])
    expect(note()).toBe(DOUBT)
    expect(currentEgress(card.getState())?.all_local).toBe(true)
    await card.ask()
    expect(note()).toBe(PENDING)
    s.patch = "answered"
    await card.save()
    expect(note()).toBeNull()
  })

  it("is silent about a lost save of something else", async () => {
    const { s, card } = await opened({ ai_mode: "local", local_llm_fallback: false })
    s.patch = "lost"
    card.edit("pause_ai", true)
    await card.save()
    expect([text(card), reportNote(card.getState())]).toEqual([UNKNOWN, null])
  })
})

describe("askWhileVisible", () => {
  beforeEach(() => void vi.useFakeTimers())
  afterEach(() => void vi.useRealTimers())

  it("asks at once, on focus, when shown again and every minute, but not while hidden", () => {
    const ask = vi.fn()
    const doc = Object.assign(new EventTarget(), { visibilityState: "visible" })
    const win = new EventTarget()
    const stop = askWhileVisible(ask, win as Window, doc as unknown as Document)
    expect(ask).toHaveBeenCalledTimes(1)
    vi.advanceTimersByTime(60_000)
    expect(ask).toHaveBeenCalledTimes(2)
    vi.advanceTimersByTime(5_000)
    // Coming back raises both events: one question.
    doc.dispatchEvent(new Event("visibilitychange"))
    win.dispatchEvent(new Event("focus"))
    expect(ask).toHaveBeenCalledTimes(3)
    doc.visibilityState = "hidden"
    doc.dispatchEvent(new Event("visibilitychange"))
    vi.advanceTimersByTime(300_000)
    expect(ask).toHaveBeenCalledTimes(3)
    doc.visibilityState = "visible"
    win.dispatchEvent(new Event("focus"))
    expect(ask).toHaveBeenCalledTimes(4)
    stop()
    win.dispatchEvent(new Event("focus"))
    vi.advanceTimersByTime(300_000)
    expect(ask).toHaveBeenCalledTimes(4)
  })
})

describe("any sequence of steps", () => {
  const CHOICE = ["ai_mode", "local_llm_fallback"]
  const START: Prefs[] = [{ ai_mode: "local" }, { ai_mode: "cloud" }, {}, { ai_mode: "local", local_llm_fallback: false }]
  // Written out here, so that a fault in the page's own comparison shows.
  const equal = (a: Prefs, b: Prefs) => [...Object.keys(a), ...Object.keys(b)].every((key) => a[key] === b[key])
  const place = (id: string | null, prefs: Prefs) => `${id}|${prefs.ai_mode}|${prefs.local_llm_fallback}`

  /** The same numbers on every run. */
  function dice(seed: number) {
    const roll = (sides: number) => {
      seed = (seed + 0x6d2b79f5) | 0
      let t = Math.imul(seed ^ (seed >>> 15), 1 | seed)
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t
      return ((t ^ (t >>> 14)) >>> 0) % sides
    }
    return { roll, pick: <T,>(from: readonly T[]) => from[roll(from.length)] }
  }

  type Step = {
    do: "choose" | "save" | "ask" | "elsewhere"
    key: string
    value: unknown
    patch: "answered" | "stored" | "late" | "lost" | "refused"
    /** How many requests later a late save is stored, possibly in one of the next steps. */
    lateBy: number
    /** Which reads fail, and from which one of the step on. */
    fails: string[]
    from: number
    /** What changes elsewhere, and before which request of the step. For a save also once it is stored. */
    change: "mode" | "fallback" | "person" | null
    at: number
  }

  type Defaults = { use_local: boolean; fallback: boolean }

  async function play(start: Prefs, owner: Defaults, steps: Step[]) {
    const people: Record<string, Prefs> = { u1: start, u2: { ai_mode: "cloud", local_llm_fallback: false } }
    let session = "u1"
    let step = steps[0]
    let requests = 0
    let changed = false
    const sent: Change[] = []
    // What the page can know: the last answer about the preferences, and what was chosen and not seen to be saved.
    let told: Prefs | null = null
    let toldOf: string | null = null
    let otherPerson = false
    let checked = false
    let wishes: Prefs = {}
    let inDoubt: string[] = []
    // What this step sent in a save that got no answer.
    let lost: Prefs = {}
    let landing: { id: string; set: Prefs; after: number } | null = null

    const changeNow = () => {
      changed = true
      if (step.change === "person") session = session === "u1" ? "u2" : "u1"
      const prefs = people[session]
      if (step.change === "mode") people[session] = { ...prefs, ai_mode: prefs.ai_mode === "local" ? "cloud" : "local" }
      if (step.change === "fallback") people[session] = { ...prefs, local_llm_fallback: prefs.local_llm_fallback === false }
    }
    const tell = (id: string | null) => {
      told = { ...people[session] }
      checked = true
      inDoubt = Object.keys(lost).filter((key) => people[session][key] !== lost[key])
      // Once seen it has landed, whatever is changed after it.
      lost = Object.fromEntries(inDoubt.map((key) => [key, lost[key]]))
      if (id !== null && id !== toldOf) {
        toldOf = id
        otherPerson = true
        wishes = {}
        inDoubt = []
        lost = {}
      }
      wishes = Object.fromEntries(Object.entries(wishes).filter(([key, value]) => told![key] !== value))
    }
    const answer = (body: unknown, status = 200) => ({ ok: status < 400, status, json: async () => body })
    const impl = (async (url: string, init?: RequestInit) => {
      const request = requests++
      const isSave = init?.method === "PATCH"
      // One change to a step: of two that cancel each other out between two readings the page cannot know.
      if (landing && --landing.after < 0 && !changed) {
        people[landing.id] = { ...people[landing.id], ...landing.set }
        landing = null
        changed = true
      }
      if (step.change && !changed && step.do !== "elsewhere" && request >= step.at) changeNow()
      if (isSave) {
        const change = JSON.parse(init!.body as string) as Change
        sent.push(change)
        inDoubt = Object.keys(wishes)
        if (step.patch === "refused") return answer({ detail: "no" }, 422)
        if (step.patch === "late") landing = { id: session, set: change.set, after: step.lateBy }
        if (step.patch !== "lost" && step.patch !== "late") people[session] = { ...people[session], ...change.set }
        if (step.change && step.at === 1 && step.change !== "person") changeNow()
        if (step.patch !== "answered") {
          lost = { ...change.set }
          throw new TypeError("fetch failed")
        }
        tell(null)
        return answer({ success: true, preferences: people[session] })
      }
      const path = url.split("?")[0].split("/").at(-1)!
      if (step.fails.includes(path) && request >= step.from) {
        if (path === "me") checked = false
        throw new TypeError("fetch failed")
      }
      const prefs = people[session]
      if (path === "me") {
        tell(session)
        return answer({ id: session, preferences: prefs })
      }
      const host = place(session, prefs)
      if (path === "egress") return answer({ all_local: false, flows: [{ id: "reflection", label: "R", host, leaves: true }] })
      return answer({ host, chat_model: "m", is_local: false, cloud_available: true, server_defaults: owner })
    }) as unknown as typeof fetch

    const card = createAISettings(impl)
    const panel = () => {
      const state = card.getState()
      const here = place(state.userId, state.prefs.server ?? {})
      const report = currentEgress(state)
      const config = currentConfig(state)
      if (report && report.flows[0].host !== here) throw new Error(`the report is for ${report.flows[0].host}, on screen is ${here}`)
      if (config && config.host !== here) throw new Error(`the server line is for ${config.host}, on screen is ${here}`)
    }
    card.subscribe(panel)

    for (step of steps) {
      requests = 0
      changed = false
      lost = {}
      const before = sent.length
      const doubtBefore = inDoubt
      if (step.do === "choose") {
        card.edit(step.key, step.value)
        if (told) {
          wishes = { ...wishes, [step.key]: step.value }
          if ((told as Prefs)[step.key] === step.value && !inDoubt.includes(step.key)) delete wishes[step.key]
        }
      } else if (step.do === "elsewhere") changeNow()
      else if (step.do === "ask") await card.ask()
      else {
        const wished = { ...wishes }
        otherPerson = false
        await card.save()
        const change = sent[before] as Change | undefined
        if (!equal(change?.set ?? {}, wished)) throw new Error("not everything that is open was sent")
        if (change && step.patch === "refused" && inDoubt.length > 0) inDoubt = doubtBefore
        const settled = checked && inDoubt.length === 0 && Object.keys(wishes).length === 0
        if (change && settled && !otherPerson && text(card) !== SAVED) throw new Error("a save that worked is not reported")
      }

      const state = card.getState()
      const view = choiceView(state)
      if (!told) {
        if (shown(state.prefs) || view.status !== "not loaded" || text(card)) throw new Error("something is claimed that was never loaded")
        continue
      }
      const screen: Prefs = { ...(told as Prefs), ...wishes }
      if (!equal(shown(state.prefs)!, screen)) throw new Error(`on screen: ${JSON.stringify(shown(state.prefs))}, not ${JSON.stringify(screen)}`)
      if (!equal(state.prefs.server!, told)) throw new Error("the saved values are not the server's")
      if ([...state.prefs.unknown].sort().join() !== [...inDoubt].sort().join()) throw new Error(`unknown: ${state.prefs.unknown}, not ${inDoubt}`)

      const defaults = view.config ? { ai_mode: owner.use_local ? "local" : "cloud", local_llm_fallback: owner.fallback } : {}
      const [chosen, saved]: Prefs[] = [screen, told].map((prefs) => ({ ...defaults, ...prefs }))
      const known = checked && !inDoubt.some((key) => CHOICE.includes(key)) && !!saved.ai_mode && !!chosen.ai_mode
      const sameFallback = chosen.ai_mode === "cloud" || (chosen.local_llm_fallback !== undefined && chosen.local_llm_fallback === saved.local_llm_fallback)
      const isSaved = known && chosen.ai_mode === saved.ai_mode && sameFallback
      if ((view.status === "saved") !== isSaved) throw new Error(`called ${view.status}, saved is ${isSaved}`)
      if (text(card) === SAVED && !(checked && inDoubt.length === 0 && equal(screen, told))) throw new Error("called saved in the message")
      if (inDoubt.length > 0 && text(card) !== UNKNOWN) throw new Error("the doubt is not mentioned")
      panel()
      if (step.do === "ask" && step.fails.length === 0 && !(currentEgress(state) && view.config)) throw new Error("no report although everything answered")
    }
  }

  it("never says more than the server did, and never less", async () => {
    const { roll, pick } = dice(20261223)
    for (let n = 0; n < 30_000; n++) {
      const steps = Array.from({ length: 6 }, (_, i): Step => {
        const key = pick(CHOICE)
        return {
          do: i === 0 ? "ask" : pick(["choose", "choose", "save", "save", "ask", "elsewhere"] as const),
          key,
          value: key === "ai_mode" ? pick(["local", "cloud"]) : pick([true, false]),
          patch: pick(["answered", "answered", "stored", "late", "lost", "refused"] as const),
          lateBy: roll(8),
          fails: pick([[], [], [], ["me"], ["config"], ["egress"], ["me", "config", "egress"]]),
          from: roll(5),
          change: pick([null, null, "mode", "fallback", "person"] as const),
          at: roll(6),
        }
      })
      const start = pick(START)
      const owner = { use_local: roll(2) === 0, fallback: roll(2) === 0 }
      await play(start, owner, steps).catch((error) => {
        throw new Error(`run ${n}, from ${JSON.stringify(start)} with ${JSON.stringify(owner)}: ${error}\n${steps.map((step) => JSON.stringify(step)).join("\n")}`)
      })
    }
  }, 30_000)
})

describe("statusText", () => {
  it("says nothing before anything is changed", async () => expect(statusText((await opened()).card.getState())).toBeNull())
})
