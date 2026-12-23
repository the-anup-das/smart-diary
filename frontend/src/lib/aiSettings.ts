import type { AIConfig } from "./aiChoice"
import { type Asked, answered, currentAnswer, NOT_ASKED } from "./answer"
import type { EgressReport } from "./egress"
import { fetchFresh } from "./fetcher"
import { type Preferences, sameValue, savePreferences } from "./preferences"
import { edit, learned, NOT_LOADED, openChange, type PreferenceState, refused, sending } from "./savedPreferences"

export type AISettings = {
  prefs: PreferenceState
  /** Whose preferences those are. */
  userId: string | null
  /** Whether the preferences were asked for and there was an answer or none came. */
  tried: boolean
  config: Asked<AIConfig>
  egress: Asked<EgressReport>
  /** The round in which the choice of model was last known to change. */
  changedIn: number
  saving: boolean
  /** How the last save ended, until the person changes something or has had time to read it. */
  attempt: "answered" | "failed" | null
}

/** The keys that decide where the diary goes. */
const CHOICE = ["ai_mode", "local_llm_fallback"]

export const currentConfig = (state: AISettings) => currentAnswer(state.config, state.changedIn)
export const currentEgress = (state: AISettings) => currentAnswer(state.egress, state.changedIn)

/** What stands next to the Save button. "Successfully" only when the server is known to have all that is on screen. */
export function statusText({ prefs, saving, attempt }: AISettings): { text: string; tone: "good" | "bad" | "plain" } | null {
  if (saving) return null
  if (prefs.unknown.length > 0) return { text: "No answer from the server. It is not known whether your changes were saved.", tone: "bad" }
  if (openChange(prefs)) {
    return attempt === "failed" ? { text: "Failed to update preferences.", tone: "bad" } : { text: "Your changes are not saved yet.", tone: "plain" }
  }
  return attempt ? { text: "Preferences updated successfully!", tone: "good" } : null
}

/**
 * The AI tab without its looks. Everything the server says comes in through `ask` or `save`, in numbered rounds:
 * an answer from before the latest round is dropped. In each round the preferences are read first, so that the
 * report on where the diary goes is never older than the choice shown above it.
 */
export function createAISettings(fetchImpl: typeof fetch = fetch) {
  let state: AISettings = { prefs: NOT_LOADED, userId: null, tried: false, config: NOT_ASKED, egress: NOT_ASKED, changedIn: 0, saving: false, attempt: null }
  let latest = 0
  const listeners = new Set<() => void>()
  const update = (next: Partial<AISettings>) => {
    state = { ...state, ...next }
    listeners.forEach((listener) => listener())
  }

  const readPreferences = async (round: number) => {
    const me = await fetchFresh<{ id?: string; preferences?: Preferences | null }>("/api/users/me", fetchImpl)
    if (round !== latest) return
    if (!me?.id) return update({ tried: true })
    const known = me.id === state.userId ? state.prefs : NOT_LOADED
    const server = me.preferences ?? {}
    const moved = CHOICE.some((key) => !sameValue(known.server?.[key], server[key]))
    update({ tried: true, userId: me.id, prefs: learned(known, server), changedIn: moved ? round : state.changedIn })
  }

  const readAnswers = async (round: number) => {
    await Promise.all([
      fetchFresh<AIConfig>("/api/ai/config", fetchImpl).then((answer) => round === latest && update({ config: answered(state.config, round, answer) })),
      fetchFresh<EgressReport>("/api/ai/egress", fetchImpl).then((answer) => round === latest && update({ egress: answered(state.egress, round, answer) })),
    ])
  }

  /** Reads everything again. A save that is on its way does so itself when it is over. */
  const ask = async () => {
    if (state.saving) return
    const round = ++latest
    await readPreferences(round)
    if (round === latest) await readAnswers(round)
  }

  return {
    getState: () => state,
    subscribe: (listener: () => void) => {
      listeners.add(listener)
      return () => void listeners.delete(listener)
    },

    ask,

    /** Asks again after the preferences could not be loaded. */
    retry: () => {
      update({ tried: false })
      return ask()
    },

    edit: (key: string, value: unknown) => update({ prefs: edit(state.prefs, key, value), attempt: null }),

    save: async () => {
      const before = state.prefs
      const change = openChange(before)
      if (state.saving || !change) return
      const round = ++latest
      update({ saving: true, attempt: null, changedIn: round, prefs: sending(before) })
      const answer = await savePreferences(change, fetchImpl)
      if (answer.outcome === "saved") {
        update({ saving: false, attempt: "answered", prefs: learned(state.prefs, answer.preferences) })
      } else {
        if (answer.outcome === "refused") update({ prefs: refused(state.prefs, before) })
        await readPreferences(round)
        update({ saving: false, attempt: "failed" })
      }
      if (round === latest) await readAnswers(round)
    },

    forgetAttempt: () => update({ attempt: null }),
  }
}

/** Asks now, when the page is seen again or gets the focus, and every minute while it is visible. Returns how to stop. */
export function askWhileVisible(ask: () => void, win: Window = window, doc: Document = document): () => void {
  let askedAt = -Infinity
  const askIfVisible = () => {
    // Coming back to a page raises two events.
    if (doc.visibilityState !== "visible" || Date.now() - askedAt < 1_000) return
    askedAt = Date.now()
    ask()
  }
  askIfVisible()
  const timer = setInterval(askIfVisible, 60_000)
  win.addEventListener("focus", askIfVisible)
  doc.addEventListener("visibilitychange", askIfVisible)
  return () => {
    clearInterval(timer)
    win.removeEventListener("focus", askIfVisible)
    doc.removeEventListener("visibilitychange", askIfVisible)
  }
}
