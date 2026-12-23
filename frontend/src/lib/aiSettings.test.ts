import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { aiChoice, choiceStatus } from "./aiChoice"
import { askWhileVisible, createAISettings, currentConfig, currentEgress, statusText } from "./aiSettings"
import { sameValue } from "./preferences"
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
const status = (card: Card) => {
  const { prefs, config } = card.getState()
  return choiceStatus(prefs, aiChoice(shown(prefs), config.last), aiChoice(prefs.server, config.last))
}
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

  it("reports a save that failed", async () => {
    for (const patch of ["lost", "refused"] as const) {
      const { s, card } = await opened()
      s.patch = patch
      card.edit("ai_mode", "cloud")
      await card.save()
      expect([mode(card), status(card), text(card)]).toEqual(["cloud", "open", FAILED])
      card.forgetAttempt()
      expect(text(card)).toBe(OPEN)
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

  it("drops the edits of someone else who was signed in before", async () => {
    const { s, card } = await opened()
    card.edit("custom_persona_prompt", "mine")
    Object.assign(s, { id: "u2", prefs: { ai_mode: "cloud" } })
    await card.ask()
    expect(shown(card.getState().prefs)).toEqual({ ai_mode: "cloud" })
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

describe("any sequence of four steps", () => {
  const saves = (["answered", "stored", "lost", "refused"] as const).flatMap((patch) => [true, false].map((reads) => ({ do: "save" as const, patch, reads })))
  const steps = [
    { do: "choose", key: "ai_mode", value: "local" },
    { do: "choose", key: "ai_mode", value: "cloud" },
    { do: "choose", key: "local_llm_fallback", value: false },
    ...saves,
    { do: "elsewhere" },
    { do: "ask", reads: true },
    { do: "ask", reads: false },
  ] as const
  const KEYS = ["ai_mode", "local_llm_fallback"]
  // expect() is too slow for some hundred thousand comparisons.
  const same = (what: string, a: unknown, b: unknown) => {
    if (!sameValue(a, b)) throw new Error(`${what}: ${JSON.stringify(a)}, not ${JSON.stringify(b)}`)
  }

  async function play(sequence: (typeof steps)[number][]) {
    const { s, card } = await opened({ ai_mode: "local" })
    // What the server last told the page, and what the person chose since and the server was not seen to have.
    let told = { ...s.prefs }
    let wishes: Prefs = {}
    let inDoubt: string[] = []
    let elsewhere = false
    const tell = () => {
      told = { ...s.prefs }
      wishes = Object.fromEntries(Object.entries(wishes).filter(([key, value]) => told[key] !== value))
      inDoubt = []
      elsewhere = false
    }
    for (const step of sequence) {
      if (step.do === "choose") {
        card.edit(step.key, step.value)
        wishes = { ...wishes, [step.key]: step.value }
        if (told[step.key] === step.value && !inDoubt.includes(step.key)) delete wishes[step.key]
      } else if (step.do === "elsewhere") {
        s.prefs = { ...s.prefs, ai_mode: s.prefs.ai_mode === "local" ? "cloud" : "local" }
        elsewhere = true
      } else if (step.do === "ask") {
        s.reads = step.reads
        await card.ask()
        if (step.reads) tell()
      } else {
        Object.assign(s, { patch: step.patch, reads: step.reads })
        const before = s.sent.length
        await card.save()
        const change = s.sent[before]
        if (change && text(card) === SAVED) same("on screen after a save", shown(card.getState().prefs), s.prefs)
        same("sent", change?.set ?? {}, wishes)
        if (change) {
          if (step.patch === "answered" || step.reads) tell()
          else if (step.patch !== "refused") inDoubt = Object.keys(wishes)
        }
      }

      const { prefs } = card.getState()
      const screen = shown(prefs)!
      same("on screen", screen, { ...told, ...wishes })
      for (const key of KEYS) {
        const known = !prefs.unknown.includes(key)
        same(`known ${key}`, known, !inDoubt.includes(key))
        if (known && !elsewhere) same(`saved ${key}`, prefs.server![key], s.prefs[key])
      }
      if (status(card) === "saved") {
        same("saved mode", screen.ai_mode, told.ai_mode)
        if (told.ai_mode === "local") same("saved fallback", screen.local_llm_fallback, told.local_llm_fallback)
      }
      if (inDoubt.length > 0) same("in doubt", [status(card), text(card)], ["unknown", UNKNOWN])
      if (text(card) === SAVED) same("called saved", screen, told)
    }
  }

  it("never calls saved what the server does not have", async () => {
    let played = 0
    const extend = async (sequence: (typeof steps)[number][]): Promise<void> => {
      if (sequence.length === 4) {
        played++
        await play(sequence).catch((error) => {
          throw new Error(`${JSON.stringify(sequence)}\n${error}`)
        })
        return
      }
      for (const step of steps) await extend([...sequence, step])
    }
    await extend([])
    expect(played).toBe(steps.length ** 4)
  }, 30_000)
})

describe("statusText", () => {
  it("says nothing before anything is changed", async () => expect(statusText((await opened()).card.getState())).toBeNull())
})
